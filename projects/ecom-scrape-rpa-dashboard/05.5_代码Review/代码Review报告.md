# 第 5.5 步 独立代码 Review 报告（R2 复审）

- 结论：🟢 **通过**（Q-004~Q-012 全部核销；无 open P0/P1；**命中 G5 关键项 → 停人等具名确认**）
- reviewer 上下文：2026-12-24 04:05 自动推进轮（夜间05）独立复审上下文（新会话，未参与 5A/5B 返工；只读代码 + 仅改映射表状态/证据列 + 台账）
- 审查范围：`05_代码/backend/app`（adapters×7 / antibot / api/common / clean / jobs / rpa/engine / cli）、`05_代码/backend/tests/test_rework.py` + fixtures、`05_代码/frontend/src`（3 视图 + App.vue + api 层抽查）、`_设计实施映射表.md` 93 行
- R1 报告存档：commit `1a7e4b9` / `8cd33f6` 中的同路径文件历史版本（本文件为 R2 覆盖版）
- approved_commit：`a4cc5eb21a6ff028b63cb15d809096902cdb7a3f`（`git rev-parse HEAD`，本轮评审开始时的 HEAD）
- 被审代码冻结点：`8cd33f602831539f9a2916ccb5e771f57b3fe0f1`（5A/5B 返工代码 + 映射表/台账首次提交，`05_代码` 110 files）
- 审批后是否还有提交：有，但**均为纯文档提交**（`303cd49`、`a4cc5eb` 及本轮评审记录提交）——`git diff --stat 8cd33f6..HEAD` 只命中 `_问题台账.md`、`_项目状态.md`、`05.5_代码Review/*.md`、`_设计实施映射表.md` 等 `*.md`，**代码零改动**
- 代码冻结声明：`05.5_代码Review/代码冻结声明.md`
- 闸门输出：`design_impl_check --stage 6` → ✅ 通过（93 条：✅90 / ⚠️2 / ❌0 / ⏳1，exit 0）；`--stage 4` → ✅ 通过（exit 0）；`app.cli check-config` → `{"ok": true, "adapters": "contract-ok", "platforms": [jd,tmall,pdd,douyin,mock], "sites": 5}`（exit 0）；`pytest -q` → **120 passed**（exit 0，其中 `tests/test_rework.py` 22 例）；`npm run build` → exit 0（`✓ built in 5.87s`）

## 一、返工项逐条核销（R1 返工清单 9 条）

| 编号 | 级别 | R1 打回点 | 复审核实（文件:行号 / 命令实测） | 核销 |
|---|---|---|---|---|
| Q-004 | P1 | D-16~D-19 四站点适配器仅 list_url | `adapters/jd.py:50-134`：`li.gl-item[data-sku]`，内嵌 `script#jd-price-data` / `window.pageData.prices` 取价（`_parse_price_json` @109），缺键回退 `i[data-price]`/DOM 文本，「面议」→ None、区间价取首价；`detail_url` @42，`parse_detail` @87。`adapters/tmall.py:45-73`：Cookie 非 ok 记 `TMALL_NO_COOKIE`，详情 None → `degraded_to_list=True` + `TMALL_DETAIL_DEGRADE_LIST` + `_fallback_from_list` 按同 sku 回退；`parse_list` @76 / `parse_detail` @104。`adapters/pdd.py:35-42` `mobile=True`、`blocked_retries=3`（`base.py:203-209` blocked 时按该值退避重试）；`parse_list` @55 解析 `window.rawData`（`_parse_raw_data` @93，stores[].goodsList 或单 goods），缺 JSON 回退 CSS @131。`adapters/douyin.py:46-86` 跳过 `data-login-required="1"`/含「登录后查看」卡片并 `last_skipped` 计数（`PageResult.skipped`，`base.py:58,266,278`），整页登录墙 `[]` + skipped=1；`fetch_detail` @107 登录/302 → None + `DOUYIN_LOGIN_SKIP where=detail`。fixtures 8 份齐全（`tests/fixtures/{jd_list,jd_detail,tmall_list,tmall_detail,pdd_list,pdd_detail,douyin_list,douyin_login_wall}.html`）；`test_rework.py` 11 例断言业务值（价格/销量/店铺/URL/跳过数）通过 | ✅ 核销 |
| Q-005 | P1 | `resume_collect` `%s`+dict 混用 | `jobs/collect_job.py:157-167` `count_ok_items` 用 `%(r)s` + `{"r": run_id}`，`:327` `resume_collect` 调用；单测 `test_count_ok_items_uses_named_placeholder`（断言 SQL 含 `%(r)s` 且不含 `%s`）+ `test_resume_collect_starts_from_next_page_no_duplicate`（cursor.page=1 → 只采 2/3/4）+ `test_resume_collect_self_heals_cursor_from_item_table`（cursor.done=30 / item=31 → 自愈基数 31、UPDATE cursor done=31）3 例通过。真实 kill→resume 实跑仍留第 6 步（D-25 保持 ⚠️） | ✅ 核销（代码级）；D-25 实跑留第 6 步 |
| Q-006 | P2 | D-15 契约缺项 | `base.py:63-78` `UNIFIED_FIELDS` 8 字段 + `missing_fields()`；`:112-118 detail_url`、`:281-299 fetch_detail`、`:302-305 parse_detail`、`:360-381 normalize`（`normalize_row` @384 为别名）；`registry.py:33-52 contract_problems` / `:55-62 check_adapters` / `:65-69 self_check`（子类缺 list_url/normalize/站点解析 → `ConfigError`；`mock.py` 以 `uses_generic_parse=True` 显式豁免）；`collect_job.py:211` `run_collect` 启动调用 `self_check()`、`:152-154 _item_ok`、`:176-190` 缺字段行记 fail（reason `parse_incomplete` / `missing:<fields>`）；`cli.py:164-183` `check-config` 输出 `adapters:"contract-ok"`，坏契约 → 退出码 2 + `[ADAPTER_CONTRACT_ERROR]`（实测 ok=true）。单测 4 例（正常自检/坏子类报红/缺字段契约/CLI 输出）通过 | ✅ 核销 |
| Q-007 | P2 | `record_metric` 写库失败无兜底 | `antibot/observability.py:46-48 fallback_path`、`:51-99 record_metric` 外层 try/except，失败把整行（含 `event:"ANTIBOT_METRIC_FALLBACK"` + error）追加 `logs/antibot_metrics_fallback.jsonl`，本地也失败降 stderr，不外抛；单测 `test_record_metric_db_failure_falls_back_to_jsonl` 断言行内容与 error 字段通过 | ✅ 核销 |
| Q-008 | P2 | D-72 写后主动失效未实现 | `api/common.py:72-111` epoch 文件 `api_cache_epoch.txt`：`current_epoch`、`invalidate_after_write`（清本进程 `_cache` + 原子递增 epoch；失败降级 `CACHE_INVALIDATE_FALLBACK`）、`:114-126 cache_get/cache_set` 带 epoch 校验（epoch 不一致立即 miss）；写方调用：`clean/pipeline.py:25-30,185`（`clean:<date>`）、`jobs/agg_daily.py:65-67`（`agg:<stat_date>`）；单测 `test_cache_invalidated_after_write_cross_process_epoch`（含模拟另一进程直接改 epoch 文件）通过 | ✅ 核销 |
| Q-009 | P2 | D-08 开关未接线 | `rpa/engine.py:235-240` `DISABLE_RPA=1` → `{"status":"skipped"}` + `RPA_DISABLED`（`cli.py:151-152` skipped 退出码 3）；`cli.py:60-71 _active_platforms` 全禁用 → stderr 汇总 + `alerts.jsonl` 的 `ALL_PLATFORMS_DISABLED`，`cmd_collect --platform all`（:80）与 `cmd_backfill --platform all`（:99）均走过滤；单测 2 例通过 | ✅ 核销 |
| Q-010 | P2 | 前端枚举漂移 | `TrendView.vue:14` `PLATFORMS=['jd','tmall','pdd','douyin','mock']`、`:17-21` SKU 选项含 `do100000 · douyin`；`HealthView.vue:15` `PLATFORM_OPTIONS` 含 `douyin`/`mock`；`CompareView.vue:19-22` `CATEGORY_OPTIONS`（个护健康在前、个护清洁 Mock 空态在后）+ `:99` v-for 渲染；`npm run build` rc=0 | ✅ 核销 |
| Q-011 | P3 | App.vue 5A 过渡文案 | `App.vue:16` 503 顶条改为「数据接口暂不可用（后端服务不可达或返回异常）…当前展示本地降级数据」、`:22` mock 黄条改为「mock 环境：后端 API 暂不可达…本地降级 stub（# MOCK）」，已无「5A 未就绪」；**残留**：`api/index.ts:15,25,33`、`api/client.ts:79,88`、`api/stub.ts:1-3` 仍有注释/错误文案「5A 并行开发中 / 契约待 5A 复核」→ 记 Q-014 P3 deferred（非阻塞） | ✅ 核销（残留另记 Q-014） |
| Q-012 | P2 | 05_代码 未提交、无锚点 | `git log`：`8cd33f6`（仅 `projects/ecom-scrape-rpa-dashboard` 110 files）+ 纯文档提交 `303cd49`、`a4cc5eb`；`git status --porcelain -- projects/ecom-scrape-rpa-dashboard` 0 行；未 push | ✅ 核销 |

**映射表回填/更正（reviewer 本轮）**：D-20 / D-23 / D-24 / D-27 / D-28 的「验证证据」行号按返工后源码更正（`base.py:226-254`、`collect_job.py:170-201`、`:176-190`、`:184-190+:277`、`:130-149+:170-201`）；其余状态不变（✅90 / ⚠️2 / ❌0 / ⏳1）。

## 二、新发现问题（本轮只审，不阻塞放行）

| ID | 级别 | 现象 | 证据 | 去向 |
|---|---|---|---|---|
| Q-014 | P3 | Q-011 只清理了 `App.vue` 可见横幅，前端 api 层注释与结构异常文案仍写「5A 并行开发中 / 契约待 5A 复核」 | `frontend/src/api/index.ts:15,25,33`、`client.ts:79,88`、`stub.ts:1-3` | deferred → 第 7 步联调 / 前端打磨（第 6.5 步拿到 openapi 后顺手清） |
| Q-015 | P3 | `DouyinAdapter.fetch_detail` 登录墙/失败时 `last_skipped` 重复计数（`parse_detail` +1 后 `fetch_detail` 再 +1；缓存路径同样翻倍）——只影响日志 skipped 数值，不影响「放弃并跳过」行为与入库数据 | `adapters/douyin.py:93,108-114` | deferred → 第 6/7 步顺手修（一行） |
| — | 台账完整性 | 夜间35 返工把 `_问题台账.md` 中 Q-011 主表整行删除（台账规则：ID 递增不回收不复用） | `_问题台账.md` 主表缺 Q-011 | reviewer 本轮已恢复 Q-011 行（状态 fixed，证据 App.vue:16/22） |

**误报与已确认不修（复审保留）**
- `record_metric` 写库失败只落本地 jsonl 不重试入库：符合「观测不阻断采集」设计（Q-007），补录属运维动作，不记问题。
- `api/health` 的 `p95_latency_ms` 取分平台/分日 P95 最大值：沿用 R1 判定（读预聚合的简化口径），可接受近似，不记问题。
- 四站点解析仅离线 fixture 验证、未对真站出网实跑：属**证据边界**（Mock 红线：默认不出网），不是缺陷；映射表/报告均已如实标注。

## 三、三层复核摘要（增量）

| 层 | 检查项 | 证据 | 结论 |
|---|---|---|---|
| 需求正确性 | D-01~D-93 映射表 93 行 | `design_impl_check --stage 4/6` exit 0；抽查返工行 D-15~D-19 / D-25 / D-72 的 ✅ 均真实对应代码与单测 | ✅ 名副其实 |
| 系统一致性 | 适配器↔collect_job↔clean↔API↔前端链路 | `missing_fields` 判定的必填/可空口径与 `stg_price_item` 双列（raw_price_text/price）一致；`DISABLE_PLATFORMS` 在 `collect_job.py:212-215` 与 `cli._active_platforms` 两处口径一致；`cache_set/cache_get` epoch 字段与 `invalidate_after_write` 写方调用点（clean/agg）闭合；前端枚举与后端 `VALID_PLATFORMS`（jd/tmall/pdd/douyin/mock）一致 | ✅ 一致 |
| 回归 | 全量后端单测 | `pytest -q` → 120 passed（原 98 + 新 22），exit 0 | ✅ 无回归 |
| 回归 | 配置装载 | `app.cli check-config` → ok=true、adapters=contract-ok、platforms 5、sites 5 | ✅ 通过 |
| 回归 | 前端构建 | `npm run build` → `✓ built in 5.87s`，exit 0（仅 chunk>500kB 提示，非错误） | ✅ 通过 |
| 回归 | 公共签名/契约 | `BaseAdapter` 仅新增方法/属性（`blocked_retries`/`last_skipped`/`uses_generic_parse`/`skipped`），`normalize_row` 保留为别名；`PageResult` 仅加默认字段；无删除/改签名；DB DDL/既有 API 契约零改动 | ✅ 无破坏 |

## 四、测试有效性（G6，增量抽检 `tests/test_rework.py`）

| 用例 | 断言对象 | 结论 |
|---|---|---|
| `test_jd_list_parses_embedded_price_json_and_dom_fallback` | 4 条 SKU 的 price/raw_price_text/sales_num/shop/url，三类分支（JSON 命中、DOM 回退、面议 None、区间首价） | ✅ 有效（断业务值） |
| `test_tmall_fetch_detail_blocked_degrades_to_list` | 302 blocked → 列表兜底同 sku 且 price=199.0 + `degraded_to_list` + 两条日志事件 | ✅ 有效（断降级路径与事件） |
| `test_pdd_list_parses_window_rawdata` | 3 条 SKU 价格（含 minNormalPrice 兜底与面议 None）、url、url_hash 非空 | ✅ 有效 |
| `test_pdd_detail_parses_rawdata_and_narrow_ua_and_retries` | rawData 详情字段 + `blocked_retries==3` / `mobile is True` 类属性 + UA 含 Mobile | ⚠️ 部分弱断言：重试 3 次的行为未驱动 `request()` 循环实测（仅断类属性），带入第 8 步补集成用例 |
| `test_douyin_list_skips_login_required_cards` / `login_wall` / `fetch_detail` | 跳过条数、保留 sku 列表、日志事件与 `where=detail`、返回 None | ✅ 有效（断跳过行为） |
| `test_count_ok_items_uses_named_placeholder` | SQL 含 `%(r)s` 且不含 `%s`、params dict | ✅ 有效（直接打 Q-005 根因） |
| `test_resume_collect_*` 2 例 | 实际抓取页列表 `[2,3,4]`、summary.items/pages、自愈 UPDATE cursor JSON | ✅ 有效（断续采路径） |
| `test_record_metric_db_failure_falls_back_to_jsonl` | fallback 文件行字段 event/platform/http_status/run_id/error | ✅ 有效 |
| `test_cache_invalidated_after_write_cross_process_epoch` | 写后 miss + 跨进程 epoch 变化 miss | ✅ 有效 |
| `test_disable_rpa_is_consumed` / `test_all_platforms_disabled_emits_summary_alert` | status=skipped/error 文本/RPA_DISABLED 日志；告警事件 + stderr + 部分禁用只过滤不告警 | ✅ 有效 |

## 五、风险变更确认（G5 关键项审批 · 本轮停人）

> 04 风险级别命中「关键」的任务：T01（口令/外部凭据装载）、T03（限速并发+站点凭据）、T08/T09/T10（事务/幂等/唯一缓冲）、T18（唯一写入口）、T19/T20（Schema 变更/账号权限/并发）、T28（部署与启动脚本）。按 G5：**5.5 通过后必须具名人工确认，审批锚定 commit**；未获确认前不得进第 6 步。

**关键项清单**

| # | 模块 | 风险级别 | 改动 | 影响链路 | 回滚方式 | approved_commit |
|---|---|---|---|---|---|---|
| 1 | T01 `config.py` + `.env` | 关键 | `.env` 凭据装载、targets/sites 强校验、config_hash | 全部采集/清洗/调度入口 | 还原 `config.py`/`cli.py`、`targets.yaml`/`sites.yaml` | `a4cc5eb21a6ff028b63cb15d809096902cdb7a3f` |
| 2 | T03/T04 antibot + `adapters/base.py` | 关键 | 令牌桶、UA/Cookie/代理池、重试冷却、antibot_metrics；返工新增 blocked 重试上限、观测写库失败落本地 jsonl | 5 平台采集请求链路 | 还原 `app/antibot/*`、`adapters/base.py` | 同上 |
| 3 | T08/T09/T10 `jobs/collect_job.py` | 关键 | 页级事务、断点续采（Q-005 `count_ok_items` `%(r)s` 修复）、stg 唯一缓冲、缺字段判 fail | 采集→清洗数据一致性 | 还原 `app/jobs/collect_job.py` | 同上 |
| 4 | T18/T19/T20 `sql/init` + `db.py` + `clean/pipeline.py` | 关键 | 14 表 DDL/分区/唯一键、rw/ro 双池、唯一写入口 upsert；返工新增写后 epoch 缓存失效调用 | 全库数据模型、API 只读面 | 还原 SQL 与 `db.py`/`pipeline.py`；分区 DROP 需人工 | 同上 |
| 5 | T28 `docker-compose.yml`/Dockerfile/nginx | 关键 | 三服务编排、启动脚本、端口 5187/8094/3306/5190 | 本地起栈/健康检查 | 还原 compose 与 Dockerfile | 同上 |

**审批锚点与冻结说明**
- `approved_commit`：`a4cc5eb21a6ff028b63cb15d809096902cdb7a3f`（`git rev-parse HEAD`，2026-12-24 复审开始时实查）
- 被审代码冻结点：`8cd33f602831539f9a2916ccb5e771f57b3fe0f1`（`05_代码` 最后一次变更）
- 审批后是否还有提交：有纯文档提交（`303cd49`、`a4cc5eb` 及本轮评审记录），`git diff --stat 8cd33f6..<审批时 HEAD>` 仅 `*.md`，**代码零改动**
- 《代码冻结声明》位置：`05.5_代码Review/代码冻结声明.md`
- 审批后任何 `05_代码/`、`docker-compose.yml`、契约、`release.json`、启动脚本的提交都会使本审批作废，须重审

**用户请回**（具名确认，示例）：`确认 a4cc5eb21a6ff028b63cb15d809096902cdb7a3f 关键项`（确认后自动进第 6 步本地冒烟：`docker compose build api web` 重建镜像 + 真跑 collect/clean/agg/report + 补 D-07 backfill、D-25 真实 kill→resume 两条 ⚠️ 实跑）

## 六、遗留项归属

- P3 deferred：Q-003（对比页右 Y 轴刻度贴边被裁、URL 非列表 sku 下拉空白）→ 第 7 步/前端打磨
- P3 deferred：Q-014（前端 api 层残留「5A 并行开发中/契约待 5A 复核」注释与错误文案）→ 第 7 步/第 6.5 步顺手清
- P3 deferred：Q-015（douyin `fetch_detail` `last_skipped` 重复计数）→ 第 6/7 步顺手修
- ⚠️ 待第 6 步实跑：D-07（backfill 按用户路径实跑）、D-25（真实 kill→resume 实跑）
- 带入第 7/8 步：第 8 步 `08_测试/p0_cases.json` 尚未产出；PDD blocked 重试行为缺集成用例（Q-004 返工测试仅断类属性）；L2 `rate_limiter/cookie_pool/proxy_pool/backoff` 无单测
- 证据边界：四站点（jd/tmall/pdd/douyin）解析为离线 fixture 验证，未对真站出网实跑