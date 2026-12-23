# 第 5.5 步 独立代码 Review 报告

- 结论：🔴 需返工
- reviewer 上下文：2026-12-24 03:14 自动推进轮（夜间05）独立评审上下文（新会话，未参与 5A/5B 编写；只读代码 + 仅改映射表状态/证据列）
- 审查范围：`05_代码/backend/app`（config / cli / db / antibot / adapters / clean / jobs / api / rpa 抽查）、`sql/init/01_schema.sql`、`sql/queries/*`、`05_代码/frontend/src`（api 层 + 4 视图 + App.vue）、`05_代码/backend/tests/` 全量执行、`_设计实施映射表.md` 全 93 行
- approved_commit：—（🔴 返工未进入 G5；且当前 git HEAD `1a7e4b9…` 是工作流仓库提交，`05_代码` 改动全部未提交，无法锚定被审代码，见 Q-012）
- 映射表复核：复核 93 行；回填 39 行（✅ 36 行 + ⚠️ 3 行）；降级 0 行；仍 ❌ 6 行（D-15、D-16、D-17、D-18、D-19、D-89）
- 闸门输出：`design_impl_check --stage 4` → 通过（exit 0）；`--stage 6` → 🔴 ❌未实现 6 条（exit 1）

## 第一层 需求正确性

| 编号 | 核实方式（文件:行号 / 命令） | 结论 |
|---|---|---|
| D-01 / D-02 | `config.py:142-189 load_targets`、`config.py:191-221 load_sites`；`py -3.11 -m app.cli check-config` → `{"ok": true, "config_hash": "b89272c6…", "platforms": 5, "sites": 5}` | ✅ 实现 |
| D-03 | `config.py:135-139 config_hash` + `collect_job.py:86-112 ensure_task` 比对 hash 决定 version+1 | ✅ 实现 |
| D-04 / D-06 | `cli.py:60-79 cmd_collect` + `collect_job.py:185-291 run_collect`；5B 12-24 实跑 5 平台各 120 条 status=ok（`_自动推进轮日志.md` 01:28 条） | ✅ 实现 |
| D-05 | `cli.py:27-47 cmd_initdb` + `db.py:208-226 create_accounts` + `01_schema.sql` 14 张表 | ✅ 实现（12-24 数据链路落库可佐证） |
| D-07 | `cli.py:81-92 cmd_backfill` 已实现，未按用户路径实跑 | ⚠️ 未验证 |
| D-08 | `collect_job.py:191-194` DISABLE_PLATFORMS 生效；`config.py:106` 只读取 DISABLE_RPA 无任何消费点；无「全部禁用→告警退出」汇总判断 → Q-009 | ⚠️ 半实现 |
| D-09 ~ D-13 | `rate_limiter.py:22-68`、`ua_pool.py:31-50`、`cookie_pool.py:21-47`、`proxy_pool.py:14-58`、`backoff.py:12-27`，均经 `adapters/base.py:60` 请求链路调用；12-24 实跑通；无单测 | ✅ 实现（边界未单测） |
| D-14 | `observability.py:44-75 record_metric`；12-24 `/api/health` 有成功率/P95；写表失败兜底缺失 → Q-007 | ✅ 主路径（异常分支缺陷） |
| D-15 | `adapters/base.py:60-110,239-310` 只有 `fetch_list` + `normalize_row`，**没有 `fetch_detail`/`normalize`**，无「子类未实现→启动自检报红」、无 8 字段缺字段判 fail → Q-006 | ❌ 未实现（契约缺项） |
| D-16 | `adapters/jd.py:14-21` 仅 1 个 `list_url`，无京东内嵌 JSON 取价解析、无详情页、无 `tests/fixtures/jd_*.html` | ❌ 未实现 |
| D-17 | `adapters/tmall.py:13-21` 仅 `list_url`，无 Cookie 态详情页、无失效 302 降级列表/RPA | ❌ 未实现 |
| D-18 | `adapters/pdd.py:13-21` 仅 `list_url`，无窄屏 UA、无内嵌 JSON 解析 | ❌ 未实现 |
| D-19 | `adapters/douyin.py:13-22` 仅 `list_url`，无「需登录→放弃该条记 skip」逻辑 | ❌ 未实现 |
| D-20 | `adapters/base.py:185-237 _raw_path/_already_fetched_today/_persist_raw` + `01_schema.sql:81 raw_page` | ✅ 实现 |
| D-21 / D-22 | `observability.py:28-41 detect_block`、`base.py:32-39 url_fingerprint`；`tests/test_adapter.py::test_detect_block_*` 3 例 + `tests/test_dedupe.py::test_url_fingerprint_*` 5 例通过 | ✅ 实现 |
| D-23 / D-27 / D-28 | `collect_job.py:152-181 commit_page` 单事务 stg+task_run_item+cursor；`:158-170` 坏 SKU 只 fail；`:256-262` partial；`01_schema.sql:58-75` 双列暂存 | ✅ 实现 |
| D-25 | `collect_job.py:294-370 resume_collect` 已写，但 `:306-308` 把 `%s` 占位符和 `{"r": run_id}` 字典混用，PyMySQL 会按 `%` 映射格式化 → 续采计数自愈不可用（Q-005） | ⚠️ 有阻断缺陷 |
| D-26 | `01_schema.sql:134 uk_platform_sku_date` + `clean/pipeline.py:28-35` upsert；12-24 五平台各 108 条无重复 | ✅ 实现 |
| D-39 ~ D-44 | `clean/normalize.py:23-76`、`clean/rules.py:69-160`；`tests/test_clean.py` 16 例（归一/必填/缺价沿用/范围/枚举/批内唯一）逐项断言业务值，pytest 通过 | ✅ 实现 |
| D-45 / D-46 | `clean/anomaly.py:18-34 detect_anomaly`、`:36-75 assign_same_groups`；`tests/test_anomaly.py` 11 例通过；12-24 clean anomaly=4 | ✅ 实现 |
| D-47 | `clean/pipeline.py:97-197` 写 clean_report + clean_issue；12-24 total=630 passed=540 blocked=90 与 issue 一致 | ✅ 实现 |
| D-48 / D-49 | `01_schema.sql` 14 张 CREATE TABLE；`:139 PARTITION BY RANGE COLUMNS(captured_date)`；`db.py:228-274 ensure_partitions` | ✅ 实现 |
| D-50 ~ D-52 | `db.py:25-83` rw/ro 双池、`:114-126 execute_many`、`clean/pipeline.py` 500 行/批；API `_q` 只走 ro（`api/main.py:84-91`） | ✅ 实现 |
| D-53 / D-54 | `sql/queries/*.sql` ROW_NUMBER/LAG 窗口查询；`tests/test_api.py` 20 例；`jobs/agg_daily.py:32-69 build_agg`；12-24 agg 5 平台 orphan=0 | ✅ 实现 |
| D-66 ~ D-70 | `api/main.py:131-286` 5 个只读接口；`tests/test_api.py` 断言响应字段、40401/40001/50301、缓存命中 | ✅ 实现（映射表「落点」列写 `api/routers/*.py` 不存在，实为 `api/main.py`） |
| D-71 / D-72 | `api/common.py:57-84` 统一包/错误码/trace_id/60s 缓存；写后主动失效未实现 → Q-008 | ✅ 主路径 |
| D-73 / D-74 | 5B 走查 10/10 PASS（`_自动推进轮日志.md` 01:28 条 + `05_代码/docs/walkthrough/` 10 张截图）；本轮复核 `App.vue`/`client.ts`/`useViewData.ts` 三态与 503 条逻辑存在 | ✅ 实现 |
| D-89 | 第 9 步人工验收证据集，尚不存在，属 👤 卡点前置；不是 5A/5B 交付物 | ❌ 按设计留到第 9 步（不计返工） |

### 映射表回填明细（reviewer 直接改状态 + 验证证据）

> 原状态全部为 `❌未实现`；回填依据见映射表「验证证据」列（内含文件:行号或命令）。

| 编号 | 原状态 | 新状态 |
|---|---|---|
| D-01 ~ D-06 | ❌未实现 | ✅已实现 |
| D-07、D-08 | ❌未实现 | ⚠️已实现未验证 |
| D-09 ~ D-14 | ❌未实现 | ✅已实现 |
| D-20 ~ D-24 | ❌未实现 | ✅已实现 |
| D-25 | ❌未实现 | ⚠️已实现未验证（Q-005 阻断） |
| D-26 ~ D-28 | ❌未实现 | ✅已实现 |
| D-39 ~ D-54 | ❌未实现 | ✅已实现 |

全表结果：✅ 84 行 / ⚠️ 3 行（D-07、D-08、D-25）/ ❌ 6 行（D-15~D-19、D-89）。

## 第二层 系统一致性

| 检查项 | 证据 | 结论 |
|---|---|---|
| 前后端字段/接口/错误语义 | `api/main.py:147-148,189-191,241-247,277-282` 字段与 `frontend/src/api/index.ts:23-67` 的 `ensureArray/ensureHealth` 校验一致；错误码 40001/40401/50000/50301 在 `client.ts:55-97` 对应 | ✅ 一致 |
| 同一概念三处命名 | DB `price_snapshot.price`/`sales_num` ↔ API `price`/`sales_num` ↔ 前端 `TrendPoint.price/sales_num` 一致 | ✅ 一致 |
| 权限矩阵 | API 全部 `_q` 走 `ro`（`main.py:87`）；写路径只用 rw；无登录/写接口，符合 internal-tool 单机口径 | ✅ 一致 |
| 前端枚举与后端枚举 | `TrendView.vue:13` 平台缺 `douyin`；`HealthView.vue:14` 缺 `douyin`/`mock`；`CompareView.vue:90-94` 品类只有演示项「个护清洁」，无 targets 实际品类「个护健康」→ Q-010 | ⚠️ 漂移 |
| 映射表落点准确性 | D-57~D-74 落点列多处指向 `api/routers/*.py`、`errors.py`、`deps.py` 等不存在路径；实际为 `api/main.py` / `api/common.py`；D-57~D-65 验证证据仅「见运行日志」 | ⚠️ 文档滞后（不单独返工，随 5A 文档一并修） |
| 过渡文案 | `App.vue:16,22,25` 仍写「后端 5A 未就绪」等，5A 已交付 → Q-011（P3） | ⚠️ 文案失真 |

## 第三层 回归

| 受影响模块 | 验证方式 | 结论 |
|---|---|---|
| 全量后端单测 | `cd 05_代码/backend && py -3.11 -m pytest -q` → exit 0，输出 98 个通过点（与 D-87 回填一致） | ✅ 无回归 |
| 适配器层 | `py -3.11 -m pytest tests/test_adapter.py -q` → exit 0 | ✅ 通过（仅覆盖 mock 快照 + 通用解析，未覆盖真站） |
| 配置装载 | `py -3.11 -m app.cli check-config` → exit 0，ok=true | ✅ 通过 |
| 并发/事务/幂等 | `collect_job.py:152-181` 页级单事务（stg+item+cursor 同提交）；`_FileLock` `:58-84` 单入口；唯一键 `uk_platform_sku_date` / `uk_run_sku`；`resume_collect` 参数缺陷见 Q-005 | ⚠️ 主链路 OK，续采断裂 |
| 异步任务失败兜底 | `collect_job.py:256-291` 失败写 failed + 抛错；中断写 interrupted；`run_collect` 并发页 await 后顺序 commit | ✅ 有兜底 |
| 公共签名变更 | 新代码未见对外公共接口签名变更；`BaseAdapter` 只新增方法 | ✅ 无破坏 |
| 尚无回归用例 | 第 8 步 `08_测试/p0_cases.json` 未产出 → 按提示词记「尚无回归用例，风险带入第 7 步」 | ⚠️ 带入第 7 步 |

## 测试有效性（G6）

| 用例编号 | 断言打的字段/状态 | 是否仅断 mock 返回值/状态码 | 结论 |
|---|---|---|---|
| `test_api.py::test_trend_ok_and_second_call_hits_cache` | `code==0`、`data[0]=={date,price:154.68,sales_num:3200,anomaly_flag:0}`、第二次 `cached==True` | 否（断业务字段+缓存标记） | ✅ 有效 |
| `test_api.py::test_health_aggregates_rates` | `req_cnt==10`、`success_rate≈0.9`、`blocked_rate≈0.1`、`p95==120` | 否（断聚合计算值） | ✅ 有效 |
| `test_api.py::test_db_not_ready_maps_to_50301` | 503 + `code==50301` + `data is None` | 否 | ✅ 有效 |
| `test_clean.py::test_missing_price_with_prev_is_imputed_not_blocked` | `passed[0]["price"]==88.5`、`imputed==1`、无 blocked | 否（断真实规则输出） | ✅ 有效 |
| `test_clean.py::test_duplicate_rule_keeps_latest_crawled_at` | 保留 120.0、拦 100.0、`rule=="duplicate"` | 否 | ✅ 有效 |
| `test_anomaly.py::test_anomaly_exact_threshold_is_not_flagged` | 阈值边界是否打标 | 否 | ✅ 有效 |
| `test_rpa_dsl.py::test_loader_rejects_invalid_dsl` | 11 类坏 DSL 抛 `FlowValidationError` + 错误关键词 | 否（断规则拒绝） | ✅ 有效 |
| `test_adapter.py::test_parse_list_snapshot_reads_embedded_json` | 30 条、`price>0`、`url_hash` 40 位 | 否 | ✅ 有效（仅 mock 快照） |
| 缺口 | 无测试覆盖 `rate_limiter/ua_pool/cookie_pool/proxy_pool/backoff/collect_job（页事务、resume）`；D-16~D-19 无任何用例 | — | ⚠️ 记入 Q-004/Q-005/Q-006，回归覆盖带入第 8 步 |

## 风险变更确认（待返工收口后提交，本次未放行）

> 04 风险级别命中「关键」的任务：T01（口令/外部凭据装载）、T03（限速并发+站点凭据）、T08/T09/T10（事务/幂等/唯一缓冲）、T18（唯一写入口）、T19/T20（Schema 变更/账号权限/并发）、T28（部署与启动脚本）。按 G5：5.5 通过后必须具名人工确认，审批锚定 commit。当前结论 🔴，以下清单仅供预告，**尚未到确认时点**。

| 模块 | 风险级别 | 改动 | 影响链路 | 回滚方式 | approved_commit |
|---|---|---|---|---|---|
| T01 config.py + .env | 关键 | .env 凭据装载、targets/sites 强校验、config_hash | 全部采集/清洗/调度入口 | 还原 `config.py`/`cli.py`、`targets.yaml`/`sites.yaml` | 待定（见 Q-012） |
| T03/T04 antibot + base.request | 关键 | 令牌桶、UA/Cookie/代理池、重试冷却、antibot_metrics | 5 平台采集请求链路 | 还原 `app/antibot/*`、`adapters/base.py` | 待定 |
| T08/T09/T10 collect_job | 关键 | 页级事务、断点续采、stg 唯一缓冲 | 采集→清洗数据一致性 | 还原 `app/jobs/collect_job.py` | 待定（含 Q-005 修复） |
| T18/T19/T20 sql/init + db.py + clean/pipeline.py | 关键 | 14 表 DDL/分区/唯一键、rw/ro 双池、唯一写入口 upsert | 全库数据模型、API 只读面 | 还原 SQL 与 `db.py`/`pipeline.py`；分区 DROP 需人工 | 待定 |
| T28 docker-compose/Dockerfile/nginx | 关键 | 三服务编排、启动脚本、端口 5187/8094/3306/5190 | 本地起栈/健康检查 | 还原 compose 与 Dockerfile | 待定 |

## 误报与已确认不修

- `collect_job.py:306` 用 `db.query(..., {"r": run_id})` 我一开始怀疑是「仅风格问题」→ 已核实 PyMySQL 对 dict 参数走 `%` 映射格式化，`%s` 会被替换成整个 dict 字符串，属真实缺陷，记 Q-005，不是误报。
- `api/health` 的 `p95_latency_ms` 取各平台/各日 P95 的最大值而非全量 P95 重算：符合架构「读预聚合、前端只格式化」的简化口径，判为可接受近似，不记问题。
- `frontend` 在 50301 时回落本地 stub 并打黄条：属 D-74/5B 走查明确验收过的降级设计（断网不白屏），不按「假数据」记问题（若后续要求 real 模式禁用 stub，另开需求）。
- `D-89` 证据集 ❌：第 9 步人工验收产物，不是 5A/5B 返工项，不计入本轮打回清单。

## 返工清单（回流 5A/5B）

**5A（阻塞 5.5 放行）**
1. Q-004 / D-16~D-19（P1，P0 功能缺失）：补齐 jd/tmall/pdd/douyin 四个适配器的站点专属解析（内嵌 JSON 取价 / Cookie 态详情 / 窄屏 UA / 公开页跳登录）+ 对应 `tests/fixtures/<platform>_*.html` fixtures 与单测；或由用户在 4 步设计层确认「本期只做 mock-only」并改设计书/映射表为 ✂️ 砍掉（不能默不作声）。
2. Q-005（P1）：修 `resume_collect` `:306-308` 的 `%s` + dict 传参，补续采单测（kill→resume 无重复无漏采）。
3. Q-006（P2）：补 `fetch_detail`/`normalize` 契约与「子类未实现→启动自检报红」；或修订 D-15。
4. Q-007（P2）：`record_metric` 写库失败兜底（try/except + jsonl 补写）不阻断采集。
5. Q-008（P2）/ Q-009（P2）：补 D-72 缓存失效说明或实现；补 DISABLE_RPA 消费点与全禁用汇总告警。
6. Q-012（P2，流程）：把 `05_代码`（及项目根 `docker-compose.yml`、映射表、台账、状态）提交到 git，拿到真实 commit SHA 后再进 5.5 复审，供 G5 `approved_commit` 锚定。

**5B（非阻塞，随 5A 同轮修）**
7. Q-010（P2）：`TrendView` 平台补 `douyin`（或改为从后端拉枚举）；`HealthView` 平台选项补 `douyin`/`mock`；`CompareView` 品类下拉按 targets 实际品类提供。
8. Q-011（P3）：清理 `App.vue` 5A 过渡文案。

**文档（随 5A 修）**
9. 映射表 D-57~D-74 落点列/证据列改为真实文件:行号（`api/main.py`、`api/common.py`；D-57~D-65 补实跑命令）；D-57~D-65 的验证证据当前只有「见运行日志」。

## 遗留项归属

- P1：Q-004、Q-005（回流 5A，修完复审）
- P2：Q-006、Q-007、Q-008、Q-009、Q-010、Q-012、Q-013（5A/5B 修；Q-012 需提交）
- P3：Q-011（第 7 步联调/前端打磨）
- 带入第 7 步：第 8 步 P0 用例尚未产出；L2 rate_limiter/cookie/proxy 等无单测