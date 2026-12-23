# antibot_strategy.md · 反爬策略与降级链（D-93 / 架构 §3 L2）

> 定位：本项目的反爬**不是「绕过/破解」**，而是「低频、可观测、可降级、可回退」。
> 不碰登录墙、不破解验证码、不伪造账号；被限流时按冷却退避并如实记录失败率（不粉饰）。
> 演示默认 `MOCK_MODE=1`，全部请求指向本地 mock 站点（127.0.0.1:5190），不依赖真实账号、不对外出网。

## 1. 五层策略栈（每次 `BaseAdapter.request` 都走完整链路）

| 层 | 模块 | 做什么 | 配置 / 参数 |
|---|---|---|---|
| ① 令牌桶限速 | `app/antibot/rate_limiter.py` | 进程内单例令牌桶，`qps` 读 `sites.yaml` 每域名一个桶，容量 1；在「发送前一刻」过门（`await gate`），`time.monotonic()` 计时，`wait_ms` 落库 | `sites.yaml rate.qps`：jd/tmall/pdd/mock 0.667（≈1.5s 一个请求）；douyin 0.5；`burst: 1`。并发槽 `concurrency`：jd/mock 4、tmall/pdd 2、douyin 1 |
| ② UA / Header 模板 | `app/antibot/ua_pool.py` | 按平台生成 UA 与常见浏览器请求头模板（`headers_template(platform, referer)`），不使用 `python-requests` 默认指纹 | 模板内置；`http2=False` 保持与浏览器一致的 HTTP/1.1 指纹面 |
| ③ Cookie 池 | `app/antibot/cookie_pool.py` | `acquire(platform)` 取可用 Cookie；无 Cookie 走匿名路径并记 `cookie_state=none`；3xx→登录页（`location` 含 login/passport）时 `mark_invalid` 剔除失效 Cookie | 仅真实站点需要 Cookie；mock 模式不需要；不存明文敏感值（`log_event` 写盘前脱敏） |
| ④ 代理池 | `app/antibot/proxy_pool.py` | `pick()` 选代理（无代理则直连 `via_proxy=False`）；请求失败 `report_failure`，成功 `report_success` | 默认空池直连；配置化，支持健康度淘汰 |
| ⑤ 退避与冷却 | `app/antibot/backoff.py` | 429/503 → **长冷却 30s** 后重试（被限流时短退避=硬闯）；网络错误（`httpx.HTTPError`）→ 指数退避 `1s×2^n`（封顶 8s），最多 `MAX_RETRIES=3` 次 | `cooldown_for_status(429|503)=30.0`；`delay_for_network_error(0..2)=1/2/4s`、cap 8s |

## 2. 风控识别（`app/antibot/observability.py detect_block`）

| 信号 | 判定 | `block_reason` |
|---|---|---|
| HTTP 429 | 状态码 429 | `rate_limit` |
| HTTP 3xx 且 `Location` 含 `login` / `passport` | 登录墙重定向 | `login_redirect` |
| 2xx 但正文前 5000 字含验证码/滑块/安全验证等关键词（如「验证码」「滑块」…） | 风控假 200 页 | `captcha` |
| 2xx 但正文含「访问受限/请稍后再试」类关键词 | 软风控 | `keyword` |

- 命中的处理：`request()` 立即 `break` 不重试（换 UA/Cookie/代理是调度层动作，不在单请求里死磕），返回 `(None, status, True)`；调用方 `fetch_list` 记 `PAGE_BLOCKED` 并继续下一页 → 整任务 `task_run.status=partial`（**部分失败链路不崩**）。
- 429/503 例外：先长冷却 30s 再 `continue` 重试，仍失败才落 blocked。

## 3. 观测与指标（`antibot/observability.record_metric` → `antibot_metrics` 表，只追加）

每行字段：`platform / url / http_status / latency_ms / wait_ms / via_proxy / cookie_state / blocked_flag / block_reason / retry_no / run_id / at / finished_at`。

- `at` = **请求发起时刻**（C03 以相邻 `at` 差 `≥1500ms` 判定限速未破防，不看平均值）；`finished_at` = 响应结束。
- 每次尝试（含重试）各 1 行 → 成功率分母含重试（C02 口径：`SUM(blocked_flag=0 AND http_status 2xx)/COUNT(*) ≥95%`）。
- 看板健康度 `/api/health`（成功率、封禁率、P95 延迟、请求数）+ 告警写 `logs/alerts.jsonl`（不外发）。

## 4. 降级链（哪层坏了怎么办）

1. **单页失败**（3 次重试或 blocked）→ 记 `PAGE_BLOCKED`，该页不进 stg，继续下一页；最终 run=`partial`，不整任务失败。
2. **平台整体被封** → `targets.yaml` 的 `disable_platforms` 停用该平台（其余平台照常出数，`PLATFORM_DISABLED` 日志）；改 `sites.yaml` 的 `qps`/`concurrency`/`selectors` 即可降级或适配改版，不改代码（ADR-02）。
3. **Cookie 失效** → 3xx 登录页信号 → 剔除并记 `cookie_state`，转匿名/低并发路径；仅真实站点需要，mock 模式不涉及。
4. **网络错误** → 指数退避重试（最多 3 次）；仍失败记 `http_status=None` 计入失败率。
5. **需要登录态/复杂翻页的真实页面** → 预留 L4 RPA 补采链路（见 `rpa_flow.md`，**当前未落地**）；RPA 只是补采，故障不影响 L2 主链路。
6. **mock 服务不可用** → `collect` 全部空页时在 stderr 打印启动命令并写 `MOCK_UNREACHABLE_HINT`，状态 `partial`，不静默。

## 5. 演练开关（D-85，mock_site `/list` 查询参数）

| 注入 | 触发条件 | 预期 |
|---|---|---|
| `inject=429` | 仅 `page=2` 返回 HTTP 429 | `detect_block → (True, rate_limit)`；`cooldown_for_status(429)=30s` 走长冷却 |
| `inject=captcha` | 仅 `page=3` 返回 200 验证码假页 | `detect_block → (True, captcha)`，不重试 |
| `inject=dirty` | 每 3 个混 1 个脏价（面议/0），常态为每 20 个混 1 个 | 脏值在解析层变 `price=None`，由 L5 清洗的 `required_price`/沿用策略处理（不编造价格） |

2026-12-23 实测：5 平台各 4 页 ×30 条正常；429→`(true,"rate_limit")`；captcha→`(true,"captcha")`；dirty 首页脏价 13/30（常态 3/30）、适配器解析 30 条中 8 条 `price=None`；`collect --platform mock` run 10 `ok / 4 页 / 120 条`。

## 6. 合规红线（R-03 / R-04）

- 只采公开商品字段（标题、价格、销量文案、店铺、链接），不采个人信息、不碰订单/账号数据。
- 限速 ≥1.5s/请求（douyin 2s），并发 ≤4；不绕验证码、不破解登录、不伪造身份。
- 默认 mock 模式；真实模式（`MOCK_MODE=0` + 真实 Cookie）仅在低频联调时手动开启，日志 `env=real` 可审计。
- 成功率/封禁率如实入库与展示，不粉饰、不删失败记录（`antibot_metrics` 只追加，保留 180 天）。