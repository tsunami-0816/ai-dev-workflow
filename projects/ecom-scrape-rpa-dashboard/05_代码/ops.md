# ops.md · 电商采集 RPA 看板 运维手册（T29 / D-80、D-83）

> 读者：夜里或早上发现出数不对的人。**照着做，不靠记忆。**
> 8 类场景与架构 §7.3 一一对应；告警处置见 §0.3；采集单入口约束见 §9。
> 所有命令默认在 `05_代码/backend/` 目录下执行（`py -3.11 -m app.cli ...`）。

## 0. 先看这三张表

### 0.1 端口 / 容器 / 目录

| 组件 | 端口 | 说明 |
|---|---|---|
| 后端 API（uvicorn） | 8094 | `py -3.11 -m uvicorn app.api.main:app --host 127.0.0.1 --port 8094` |
| 前端看板（vite / nginx） | 5187 | 构建产物在 `05_代码/frontend/dist` |
| mock 站点（仅 mock 模式） | 5190 | `py -3.11 -m uvicorn mock_site.app:app --host 127.0.0.1 --port 5190` |
| MySQL（共用容器 `ecom-mysql`） | 3310 | 库 `ecom_scrape`；账号 root / ecom_rw / ecom_ro 见 `.env` |
| 数据目录 | — | `data/raw/` `data/reports/` `data/rpa_run/`；日志 `logs/*.jsonl` |

日志文件（`logs/`，全部 jsonl，一行一事件；**脱敏**：Cookie / 口令 / token / authorization / api_key 自动打码为 `***`；
磁盘写失败会降级打到 stderr `[LOG_FALLBACK]`，不会把业务打挂）：

| 文件 | 内容 | 检索键 |
|---|---|---|
| `logs/collect.jsonl` | 采集 run 起止 / 分页被拦 / 失败 | `run_id`、`platform` |
| `logs/clean.jsonl` | 清洗起止 / 失败 | `run_date` |
| `logs/report.jsonl` | Excel 日报生成 / 失败 | `run_date` |
| `logs/scheduler.jsonl` | 调度器启动（两 job + 下次触发）、重试 | `job` |
| `logs/api.jsonl` | 每个请求一行（`trace_id`/path/status/elapsed_ms）+ 业务错误行 | `trace_id` |
| `logs/alerts.jsonl` | 告警（`level=error/warn` + `job`/`rule`/`reason`/`detail`） | `job`、`rule` |

### 0.2 最常用的 6 条命令

```powershell
py -3.11 -m app.cli wait-db                                  # 等 MySQL 就绪（60s 退避重试）
py -3.11 -m app.cli collect --platform mock                  # 采集（mock 模式）
py -3.11 -m app.cli clean --date 2026-12-23                  # 清洗某日 stg → product + price_snapshot
py -3.11 -m app.cli agg --date 2026-12-23                    # 预聚合 agg_daily_platform
py -3.11 -m app.cli report --date 2026-12-23                 # 生成 Excel 日报 → data/reports/ + report_file
py -3.11 -m app.cli backfill --date 2026-12-22 --platform mock   # 补采漏跑日期
py -3.11 scripts/recalc_check.py --date 2026-12-23           # C09 公式重算对账（Excel vs DB）
py -3.11 scripts/reconcile_check.py --date 2026-12-23        # C09 三方对账（Excel/DB/API）+ 孤儿快照
py -3.11 -m app.jobs.scheduler --list-jobs                   # 看两个定时 job 与下次触发时间
```

CLI 退出码：`0` 成功；`1` 运行时错误（含 DB 未就绪）；`2` 配置非法（不发任何请求）；`3` 外部工具缺失（可降级）；
`4` 采集锁冲突（第二个采集进程，见 §9）。

### 0.3 告警怎么处置（`logs/alerts.jsonl` 一行一条，不外发）

| 告警（rule / event） | 级别 | 触发 | 处置 |
|---|---|---|---|
| `report_failed` / `job=report` | ERROR | `report_file.status=failed` 或 report job 重试 1 次仍失败 | 看 `logs/report.jsonl` 最后一条 error → 磁盘满 / 文件被 Excel 占用（见 §5）→ 修完重跑 `py -3.11 -m app.cli report --date <日>` |
| `db_not_ready` | ERROR | CLI 连不上 MySQL | `docker ps` 看 `ecom-mysql` 是否 Up → `docker start ecom-mysql` → `py -3.11 -m app.cli wait-db` |
| `DB_PASSWORD_MISSING` | WARN | `.env` 没配库口令（`log_event("alerts", event="DB_PASSWORD_MISSING")`） | 复制 `.env.example` 为 `.env` 并填 `MYSQL_PASSWORD` |
| `cli_uncaught` | ERROR | CLI 未捕获异常 | 按 `logs/<cmd>.jsonl` 最后一条定位；`cmd` 字段给出子命令 |
| `ORPHAN_SNAPSHOTS` | WARN | `price_snapshot` 有快照找不到 product（孤儿 >0） | 跑 `py -3.11 scripts/reconcile_check.py --date <日>` 看 `orphan_snapshots`；>0 说明绕过单写入口写了数据（严重，回第 5 步查） |
| `collect_failed`（`task_run.status=failed`） | ERROR | 采集 run 失败 | 看 `logs/collect.jsonl` 最后一条 error → 分辨 DB / 网络 / 解析 → 修完 `backfill --date` 补采 |
| `blocked_spike`（`blocked_rate > 25%`） | ERROR | 单平台封禁率 >25% | 把该平台加进 `.env` 的 `DISABLE_PLATFORMS` → 换 Cookie/代理 → 后续转 RPA 低频（L4） |
| `success_rate_low`（<95%） | WARN | 当日成功率 <95% | 降并发（`config/sites.yaml` concurrency=1）、间隔加长、切 UA 池 → 观察 1 小时 |
| `partition_missing`（MySQL 1526） | ERROR | 跨月未补分区 | `py -3.11 -m app.cli initdb`（幂等，含 `ensure_partitions` 跨月补齐） |
| `rpa_failed`（`rpa_run.status=failed`） | WARN | RPA 流程失败 | 看 `data/rpa_run/<run_id>/step_*_fail.png` → 修选择器 → 升流程版本 |

调度失败模型（T27）：job 抛错 → 等 `SCHEDULER_RETRY_DELAY_SEC`（默认 300s）重试 1 次 → 仍失败写 `alerts.jsonl`
（`job` / `run_id` / `reason`）。同一 job `max_instances=1`（不重入）、`coalesce=True`（错过只跑一次）、
`misfire_grace_time=3600`。手动演练：`py -3.11 -m app.jobs.scheduler --once report --retry-delay 2`。

---

## 1. 每日巡检清单（5 项，3 分钟）

```powershell
# ① 任务状态：最近 run 是否 ok / partial / failed
py -3.11 -c "from app import db; import json; print(json.dumps(db.query('SELECT r.id, t.platform, r.status, r.snapshot_cnt, r.started_at FROM task_run r JOIN task t ON t.id=r.task_id ORDER BY r.id DESC LIMIT 5'), ensure_ascii=False, default=str))"
# ② 成功率 / 封禁率 / P95（近 7 日，可直接看接口）
curl.exe -s "http://127.0.0.1:8094/api/health?days=7"
# ③ 报表产物：report_file 当日行 + 文件在不在
py -3.11 -c "from app import db; import json; print(json.dumps(db.query('SELECT run_date, status, elapsed_ms, byte_size, path FROM report_file ORDER BY run_date DESC LIMIT 3'), ensure_ascii=False, default=str))"
# ④ 异常数 / 清洗拦截：clean_report 当日
py -3.11 -c "from app import db; import json; print(json.dumps(db.query('SELECT run_date, status, total, passed, blocked, imputed, anomaly FROM clean_report ORDER BY run_date DESC LIMIT 3'), ensure_ascii=False, default=str))"
# ⑤ 磁盘：data/ 与 logs/ 占用；stg 未处理行数（R-11：>0 说明清洗没跑/失败）
py -3.11 -c "from app import db; import json; print(json.dumps(db.query(\"SELECT captured_date, SUM(cleaned_flag=0) AS pending FROM stg_price_item GROUP BY captured_date ORDER BY captured_date DESC LIMIT 3\"), ensure_ascii=False, default=str))"
```

判定：② 成功率 <95% → WARN；封禁率 >25% → ERROR；P95 >8000ms → WARN。③ 无当日行或 `status=failed` → §5。
④ `blocked/total` 连续 2 日 >20% → WARN（疑似站点改版）。⑤ `pending>0` → §6 重跑清洗。

## 2. 一键起 / 停 / 重建

容器态（T28 已落地：项目根 `docker-compose.yml`，含 api / scheduler / web 三服务 `restart: unless-stopped`；
容器名 `ecom-api` / `ecom-scheduler` / `ecom-web`；`05_代码/backend/Dockerfile` 与 `05_代码/frontend/Dockerfile` 构建；
容器内经 `host.docker.internal:3310` 连宿主机共用 MySQL `ecom-mysql`，`data/`、`logs/` 直接挂 `05_代码/backend/{data,logs}`）：

```powershell
cd "D:\lg\project\工作流测试\projects\ecom-scrape-rpa-dashboard"
docker start ecom-mysql                 # 外部共用 MySQL 不在 compose 默认里，先起它
docker compose up -d                    # 起全栈（build + 起 api/scheduler/web）
docker compose --profile mock up -d     # 额外起 mock_site（127.0.0.1:5190，MOCK 模式采集用）
docker compose down                     # 停 compose 三服务（不删卷；ecom-mysql 另 docker stop）
docker compose up -d --build            # 改代码/Dockerfile 后重建（web 需先 npm run build 更新 dist）
docker compose ps                       # 看三服务 healthy 状态
docker compose logs -f api              # 看某个服务日志
```

国内网络 pip 慢时：`$env:PIP_INDEX_URL="https://mirrors.ustc.edu.cn/pypi/simple/"; docker compose build --build-arg PIP_INDEX_URL=$env:PIP_INDEX_URL`（compose 里 `${PIP_INDEX_URL}` 会自动传给 build-arg）。
换机自建 MySQL：`docker compose --profile standalone up -d mysql`（映射 127.0.0.1:3311，避免与共用容器 3310 冲突），同时把 api/scheduler 的 `DB_PORT` 改 3311。
`backend` 镜像默认基底 `python:3.11-slim`；RPA 落地后可用 `--build-arg BASE_IMAGE=mcr.microsoft.com/playwright/python:v1.48.0-jammy` 换成带 Chromium 的基底。

本地开发态（容器未起 / 只想调一个服务时）：

```powershell
docker start ecom-mysql
py -3.11 -m uvicorn app.api.main:app --host 127.0.0.1 --port 8094
py -3.11 -m uvicorn mock_site.app:app --host 127.0.0.1 --port 5190        # mock 模式才需要
py -3.11 -m app.jobs.scheduler                                              # 常驻调度（02:00 collect / 08:00 report）
```

收尾一定要关后台（内存只有 16G，见 §10）：容器态 `docker compose down`（含 `--profile mock` 起的 mock_site）+ `docker stop ecom-mysql`；
本地态 `taskkill` 掉 8094/5190 的 python 进程。`scripts/auto_cleanup.py` 的容器清单已含 `ecom-api/ecom-scheduler/ecom-web/ecom-mock-site/ecom-standalone-mysql/ecom-mysql`。

## 3. 端口冲突处理

现象：起 API/前端/mock_site 报 `11348/10048 端口已被占用`。

```powershell
netstat -ano | findstr ":8094 :5187 :5190 :3310"    # 最后一列是 PID
tasklist /FI "PID eq <PID>"                          # 看是谁
taskkill /PID <PID> /T /F                            # 确认是旧的本项目进程再杀
```

- 3310 被占：多为 `ecom-mysql` 已起（正常）或别的 MySQL 容器 —— 不要乱杀，先 `docker ps` 看清名字。
- 换个端口：改 `.env` 的 `API_PORT` 或 uvicorn `--port`（同时改 `frontend/vite.config.ts` 的代理目标）。
- 计划任务/自动推进轮的端口表是 8080–8097 / 5173–5187 / 5190；起服务前先 `netstat` 确认空闲。

## 4. Cookie 失效处理（仅真实站点；mock 模式不需要）

现象：`antibot_metrics.cookie_state='invalid'` 增多 / `blocked_reason='login_redirect'` / `/api/health` 封禁率升高。

1. 浏览器重新登录对应平台，导出 Cookie JSON；
2. 覆盖 `config/cookies/<platform>.json`（该目录 `.gitignore`，用完即清，不提交、不进日志）；
3. 重启常驻进程让池子重载：容器态 `docker compose restart scheduler`；本地态 Ctrl-C 后重起 `python -m app.jobs.scheduler`；
4. 没有 Cookie 也能跑：`cookie_pool` 空时走无 Cookie 路径（`cookie_state=none`），只是可采字段/页数变少；
5. 仍被拦：走降级链（换 UA → 换代理 → 降并发 → 转 RPA 低频 → 人工兜底），或临时 `DISABLE_PLATFORMS` 停该平台。

## 5. 报表被占用 / 重新生成

现象：`report` 失败（`logs/report.jsonl` 里 `REPORT_FAILED`，常见 `PermissionError` —— 报表文件正被 Excel 打开）。

1. 关掉正在打开 `data/reports/ecom_report_YYYYMMDD.xlsx` 的 Excel 窗口；
2. 重跑：`py -3.11 -m app.cli report --date YYYY-MM-DD`（同日重跑：覆盖同名文件 + `report_file` 走 `uk_run_date` upsert，不会撞 1062）；
3. 仍失败看磁盘空间；生成失败**不会删旧报表**，旧文件仍在；
4. 生完建议补一次对账：`py -3.11 scripts/recalc_check.py --date YYYY-MM-DD`、`py -3.11 scripts/reconcile_check.py --date YYYY-MM-DD`（后者需 API 8094 在跑；引擎：LibreOffice 优先，本机没装时自动回退 Excel COM，两者都没有退出码 3）。

## 6. 跨月分区补齐 + 当日清洗重跑（R-11）

**分区补齐**（现象：写 `price_snapshot` 报 MySQL 1526 `Table has no partition for value`）：

```powershell
py -3.11 -m app.cli initdb          # 幂等；内含 db.ensure_partitions()：对 pmax 做 REORGANIZE 补当月+未来 2 月
```

`db.ensure_partitions()` 也可以单独调；补完用 `SHOW CREATE TABLE price_snapshot` 看分区列表是否覆盖到目标月份。

**清洗没跑 / 失败（stg 有数据但 `cleaned_flag=0`，报表少一天）**：

```powershell
py -3.11 -m app.cli clean --date YYYY-MM-DD     # 重跑清洗（同日幂等：clean_issue 先删后写、clean_report/report_file 走 upsert）
py -3.11 -m app.cli agg --date YYYY-MM-DD       # 重算平台预聚合
py -3.11 -m app.cli report --date YYYY-MM-DD    # 重出报表
```

`price_snapshot` 写入口唯一（`app/clean/pipeline.py` 里的 `PRICE_SNAPSHOT_UPSERT_SQL`）；**不要手写 SQL 修价**（T18 验收：全库该 INSERT 仅 1 处）。

## 7. 数据重置（按保留期清理；默认 dry-run）

保留期（架构 §7.4）：`raw_page` 文件 + `stg_price_item` 30 天 / 7 天、`clean_issue` 90 天、`data/reports` 90 天、
`antibot_metrics` 180 天、`logs/*.jsonl` 90 天；`price_snapshot` 永久（按年 DROP PARTITION）。

```powershell
py -3.11 -m app.cli prune --days 30 --dry-run    # 先看将删清单（默认就是 dry-run）
py -3.11 -m app.cli prune --days 30 --execute    # 确认清单后再真删
```

（`prune` 子命令的完整实现随 T30 落地；本节的保留期口径以架构 §7.4 为准，删之前必须先 `--dry-run` 看清单。）

## 8. 备份与恢复

```powershell
# 备份（每日一条；库在共用容器 ecom-mysql 里）
docker exec ecom-mysql mysqldump -uroot -p<root口令> --single-transaction ecom_scrape > backup\ecom_scrape_YYYYMMDD.sql
tar -czf backup\reports_YYYYMMDD.tar.gz data\reports   # 报表产物（xlsx 可直接重开）
# 恢复（先建空库或覆盖）
Get-Content backup\ecom_scrape_YYYYMMDD.sql | docker exec -i ecom-mysql mysql -uroot -p<root口令> ecom_scrape
```

备份文件不进 git、不放 `data/` 下；口令从 `.env` 读，不写进脚本。
`data/reports/*.xlsx` 与 `report_file` 表行一一对应（`run_date` 唯一），恢复后跑一次 `reconcile_check.py` 验证。

## 9. 采集单入口约束（D-83 / C03）

- 令牌桶是**进程内单例**（容量 1、1/1.5s 补充）：同时跑两个采集进程 = 实际 QPS 翻倍 = 限速破防。
- 硬约束：`run_collect` / `resume_collect` 进门前抢 `data/collect.lock` 文件锁（含 PID/时间）；
  抢不到 → 抛 `CollectLockError` → CLI **退出码 4**，提示"已有采集进程在运行"。
- 锁超过 2 小时视为陈旧（进程被强杀遗留）可自动接管；正常退出/异常退出都会删锁。
- 因此：**任何时候只允许一个采集进程**；补采 `backfill`、调度 job、手工 `collect` 三者不要同时跑；
  看到退出码 4 不要重试，等前一个跑完或确认前一个进程已死（`tasklist` / `logs/collect.jsonl` 的 `RUN_DONE`）。
- 演练：并发起两个 `cli collect --platform mock` → 第二个必须退出码 4。

## 10. 资源底线（R-12）

本机 16G 内存（可用约 3.8G 给本项目）：跑 RPA/Chromium 前先 `docker stop` 其他项目容器；
`RPA_MAX_BROWSERS=1`；compose 内存上限合计 3.06g。自动推进轮（WORKFLOW_SOP §5.10）收尾必须
`scripts/auto_cleanup.py` 关掉 8080–8097 / 5190 的进程与 `ecom-mysql` 容器 —— 夜里没人看着，后台不许常驻。

## 11. 首屏性能探针（T30 / D-81 / C10）

- 打点：前端 `src/composables/useViewData.ts` 在每次拉数完成且 DOM 更新后写
  `window.__dataReadyAt = performance.now()`（同在 `__dataReadyState` 记 ready/empty/error）。
- 脚本：`05_代码/backend/scripts/perf_probe.py`（宿主 py -3.11，需 `playwright==1.48.0` + chromium；
  容器 5187 栈先起）。
  ```
  cd 05_代码/backend
  py -3.11 scripts/perf_probe.py --runs 10 --json-out data/reports/perf_probe.json
  # 默认 URL http://127.0.0.1:5187/#/compare；可 --url 换页面、--threshold-ms 1500（C10）
  ```
- 口径：每次新 browser context（冷缓存）→ 取最早一条 `/api/` 资源 `fetchStart` → `__dataReadyAt`，
  单次耗时 = 两者之差；P95 用最近秩法。打点缺失 → 退出码 2（不出假数）；未装 playwright/内核 → 3；
  P95 超阈值 → 1。2026-12-23 实测：P50=137.1ms，P95=267.1ms（10 次，阈值 1500 PASS）。
## 12. RPA 补采运行与故障演练（T11–T14 / D-29~D-38 / C08）

- 前置：宿主 py -3.11 + playwright==1.48.0 + chromium（`C:\Users\25399\AppData\Local\ms-playwright\chromium-1140`）、
  mock 站点 5190 已起（`py -3.11 -m uvicorn mock_site.app:app --host 127.0.0.1 --port 5190`）、ecom-mysql 已起（3310）。
  RPA 只在宿主跑（容器内无浏览器内核）；RPA 是补采，失败不影响 L2 主链路。
- 正常跑（mock 流程 6 步：goto → wait → assert → scroll → extract → screenshot）：
  `
  cd 05_代码/backend
  py -3.11 -m app.cli rpa --flow mock_price_scan [--date 2026-12-24] [--keyword 超薄]
  # 退出码 0=ok；3=playwright/chromium 缺失（skipped，跳过当日 RPA 补采）；1=failed；2=DSL 非法（不写库不开浏览器）
  `
  结果：`rpa_run` 1 行（status/steps_ok/steps_total/screenshot_dir/log_path/error）→ `/api/tasks` 的 `rpa` 字段可查；
  产物目录 `data/rpa_run/run_<id>/`：`steps.json`（每步耗时/尝试次数）、`items.json`、`list_loaded.png`。
  抽取 30 条只写 `stg_price_item`（`run_id = 100000000 + rpa_run.id`，与 task_run.id 不撞号），**不写 `price_snapshot`**；
  后续按常规 `cli clean --date <日期>` 由唯一写入口清洗落价格表。
- 故障演练（C08 取证，一条命令复现失败截图）：
  `
  py -3.11 -m app.cli rpa --flow mock_price_scan --inject-fault selector
  # 预期退出码 1；rpa_run.status=failed；run_<id>/step_2_fail.png + step_2_fail.json（url/visible_text 前 500 字/error）
  `
- 排查：`selector not found: css=...` → 先看 mock 站点 5190 是否在跑（`curl http://127.0.0.1:5190/health`），再看 flow 选择器与
  `mock_site/app.py` 的 HTML（`div.item-card[data-sku] / a.title / span.price / span.sales / span.shop`）；
  `Chromium 启动失败` → `py -3.11 -m playwright install chromium`；`step_*_fail.png` 缺失 → 检查 data 目录写权限（WARN 在 logs/rpa.jsonl）。
- 合规：只对本地 mock 站点实跑；`flows/jd_price_scan.yaml` 仅作 DSL 示例与校验，**未对真实京东执行**；失败不重试登录、不碰验证码。
