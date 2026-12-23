# rpa_flow.md · RPA 流程说明 + 商业 RPA 对照（D-93 / 架构 §3 L4）

> **当前实现状态（2026-12-24 更新）**：L4 RPA 链路（T11–T14）**已落地并实跑取证** ——
> `05_代码/backend/app/rpa/{loader,actions,engine}.py` + `05_代码/backend/flows/{mock_price_scan,jd_price_scan}.yaml`
> + `tests/test_rpa_dsl.py`（24 用例）；`python -m app.cli rpa --flow mock_price_scan` 实测 6/6 步 ok、抽 30 条写 `stg_price_item`、
> `rpa_run` 记 ok；`--inject-fault selector` 实测 `rpa_run.status=failed` + `step_2_fail.png` + `step_2_fail.json`。
> **诚实边界**：`flows/mock_price_scan.yaml` 只在本地 mock 站点（5190）实跑；`flows/jd_price_scan.yaml`（5 步示例）只通过 DSL 校验，
> **未对真实京东站点执行**（需登录态/人工值守，且本项目全程 MOCK_MODE=1）；RPA 只是补采，不是任何演示/验收的必经路径。
> 实测原始输出见 §6。

## 1. 定位（L4 = 补采，不是主链路）

| 链路 | 适用 | 入口 | 失败影响 |
|---|---|---|---|
| L2/L3 适配器主链路（已实现） | 公开列表页、内嵌 JSON、常规分页 | `cli collect --platform jd|tmall|pdd|douyin|mock` | 单页失败不影响整任务（`partial`） |
| L4 RPA 补采（设计，未实现） | 需要登录态、懒加载滚动、复杂翻页/交互的真实站点 | `cli rpa --flow flows/jd_price_scan.yaml --keyword ...` | 只跳过当日 RPA 补采，**L2 主链路不受影响** |

红线：RPA 抽取结果写 `stg_price_item`（与 L3 同一个写入函数），**不直接写 `price_snapshot`**（`price_snapshot` 唯一入口是 `app/clean/pipeline.py`，ADR-10）。

## 2. 流程 DSL 设计（`flows/*.yaml` → `app/rpa/loader.py` 校验 → `app/rpa/engine.py` 顺序执行）

- 变量：`${keyword}` 等参数；`rpa_flow` 表保存流程定义的版本（最新启用版本生效）。
- 步骤类型（9 种）：`goto / click / type / wait / extract / loop / scroll / screenshot / assert`。
- 校验规则（`loader.py`，不过校验不启动浏览器）：
  - 步骤类型必须 ∈ 9 种；
  - `assert` 必须带 `expect`；
  - 每个选择器必须声明定位方式 `by ∈ {role, text, css}`；
  - `scroll` 必须给 `until`（到底判定选择器）或 `times`（最大滚动次数），禁止裸无限滚动；
  - `wait` 只允许 `selector` 或 `networkidle`，**不允许裸毫秒 sleep**（显式等待优先）。
- 执行（`engine.py`，Playwright Chromium + `RPA_MAX_BROWSERS=1`，宿主需 `playwright==1.48.0` + chromium，本轮已装）：
  - 每步默认 `timeout=15s`、`retries=2`；等待一律 `wait_for_selector(state='visible')` / `networkidle`；
  - `extract` 支持 `loop` 遍历卡片列表（`as: items[]`）与前置 `scroll until=<selector>`（懒加载到底再抽）；
  - 输出 8 字段与 L2 适配器同构（`sku_id/title/shop/price_text/sales_text/url/...`），直接送 L5 清洗。
- 失败与取证：
  - 失败步骤截图 → `data/rpa_run/<run_id>/step_<n>_fail.png` + 上下文（URL、可见文本前 500 字）；
  - `rpa_run` 表记 `status/screenshot_dir/log_path/步骤耗时`；
  - 故障演练：`cli rpa --inject-fault selector` 故意把某步选择器改成不存在的值，制造失败并留截图 —— C08「失败截图 ≥1 次留证」的确定性取证入口（不靠碰运气）；
  - 登录页出现 → `assert` 失败 → 截图 → `status=failed`，**不重试登录、不碰账号安全策略**；
  - Chromium 启动失败 → 记日志并跳过当日 RPA 补采。

## 3. 目标流程示例（计划落盘为 `flows/jd_price_scan.yaml`）

```yaml
# 示例（设计态，尚未落地）：打开京东搜索 → 断言列表可见 → 滚动到底 → 抽取卡片 → 截图
name: jd_price_scan
version: 1
steps:
  - goto: "https://search.jd.com/Search?keyword=${keyword}"
  - wait: { selector: "li.gl-item", by: css }
  - assert: { selector: "li.gl-item", by: css, expect: visible }
  - scroll: { until: "li.gl-item:last-child", by: css, times: 5 }
  - extract:
      as: items[]
      loop: { selector: "li.gl-item", by: css }
      fields:
        sku_id: { selector: "[data-sku]", by: css, attr: data-sku }
        title: { selector: ".p-name em", by: css }
        price: { selector: ".p-price i", by: css }
        sales: { selector: ".p-commit a", by: css }
        shop: { selector: ".p-shop a", by: css }
        url: { selector: ".p-name a", by: css, attr: href }
  - screenshot: "list_loaded.png"
```

## 4. 与商业 RPA 的对照（能力映射，不是使用声明）

> 本项目**没有使用**影刀/UiPath/Power Automate 等商业 RPA 产品；下表只说明「同一类能力在本项目里对应什么」。

| 能力 | 商业 RPA（影刀 / UiPath / Power Automate） | 本项目对应 |
|---|---|---|
| 流程编排 | 可视化拖拽流程块 | YAML 流程 DSL（9 种步骤）+ 版本化 `rpa_flow` 表 |
| 选择器 | 录屏拾取元素 / XPath | `by ∈ {role,text,css}` 显式声明 + `loader.py` 强校验 |
| 等待与稳定性 | 等待元素/窗口 | 显式等待 `visible` / `networkidle`，禁裸 sleep；每步 timeout+retries |
| 循环与滚动 | 「循环相似元素」「滚轮」组件 | `loop` 遍历卡片列表 + `scroll until/times` 防无限滚动 |
| 失败取证 | 截图 + 录屏 + 日志 | 失败步骤截图 + URL/文本快照 + `rpa_run` 步骤耗时明细 |
| 数据落地 | 写 Excel / 数据库连接器 | 抽取 8 字段与 L2 适配器同构 → 写入 `stg_price_item` → 统一 L5 清洗 |
| 运行治理 | 机器人调度、队列 | 本地单浏览器（`RPA_MAX_BROWSERS=1`）、失败不重试登录、无外发 |
| 成本/部署 | 商业授权、Windows 机器人宿主机 | 开源 Playwright（Apache-2.0），本地 Docker/宿主均可跑 |

## 5. 验收口径（实现后的检查项）

- `pytest` 增 `test_rpa_dsl.py`（6 个测试域补齐 D-87：DSL 校验 9 类型/assert 必有 expect/by 枚举/scroll 必须有 until|times、引擎步骤顺序与失败截图、注入故障 → `rpa_run.status=failed` + 截图存在）。
- `C08`：`cli rpa --inject-fault selector` 至少产 1 张失败截图并登记 `rpa_run`。
- 实跑：mock 站点上跑通一条 `flows/mock_price_scan.yaml`（`goto /list → extract → 写 stg`），证明引擎与 L3 共用写入函数。

## 6. 实测记录（2026-12-24，宿主 `py -3.11` + playwright 1.48.0 + chromium-1140 + mock_site 5190 + ecom-mysql 3310）

| 命令 | 退出码 | 实测结果 |
|---|---|---|
| `py -3.11 -m pytest -o addopts=""` | 0 | **98 passed in 15.29s**（6 域：adapter/clean/anomaly/dedupe/excel/api/rpa_dsl；rpa_dsl 24 例：9 动作校验、坏 DSL 11 类拒绝、版本规则、flaky 选择器优先级、引擎 extract/loop/type/click/role/text fallback/scroll/失败截图、inject-fault、RawItem 8 字段映射） |
| `py -3.11 -m app.cli rpa --flow mock_price_scan` | 0 | `rpa_run_id=1 status=ok steps_ok=6/6 items=30 stg_written=30`；`data/rpa_run/run_000001/`：`steps.json`（goto 31ms / wait 61ms / assert 16ms / scroll 3780ms / extract 7578ms / screenshot 94ms）、`items.json`、`list_loaded.png`(119349B)；`rpa_flow` 1 行（mock_price_scan v1，`yaml_hash=91a42500…`） |
| 同上再跑一次（故障演练）`--inject-fault selector` | 1（预期） | `rpa_run_id=2 status=failed steps_ok=1/6 failed_step=2`，error=`selector not found: css='#__rpa_injected_fault__'`；`data/rpa_run/run_000002/`：`step_2_fail.png`(119349B)、`step_2_fail.json`（url=`http://127.0.0.1:5190/list?platform=mock&page=1&date=2026-12-24`、visible_text 前 500 字、captured_at）、`steps.json`；`rpa_flow` 版本仍 v1（内容 hash 未变 → 不递增，`flow_created=false`） |
| `py -3.11 -m app.cli rpa --flow <故意写错动作名 clik 的 yaml>` | 2 | stderr `[RPA_DSL_INVALID] … 未知动作 'clik'`；`rpa_run` 行数仍 2、`rpa_flow` 仍 1 → 未写库、未打开浏览器 |
| DB 核对 | — | `stg_price_item` 2026-12-24：`run_id=100000001`（= `RPA_STG_RUN_ID_BASE 100000000 + rpa_run.id 1`）30 行，其中 `price IS NULL` 3 行（`面议`/`--` 原文保留）；`price_snapshot` 总数 236 前后不变 → **RPA 不写价格表**（唯一入口仍是 `clean/pipeline.py`） |
| `GET /api/tasks?limit=2`（uvicorn 8094 临时起，验证后关闭） | — | `data[0].rpa = {"flow_name":"mock_price_scan","status":"failed","steps_ok":1,"steps_total":6,"screenshot_dir":"…run_000002"}`（`latest_rpa.json.sql` 取最近一次 rpa_run，D-35 可查） |

实现与设计口径的差异（均向后兼容、已写进 `loader.py` 注释）：
- `extract.fields` 支持 `{self: true, attr: data-sku}` 读循环卡片自身属性（mock 卡片的 `data-sku` 挂在卡片上，不在子节点）；
- `loop` 步骤选择器支持 `{selector: "...", by: css}` 简写；`extract`/`wait`/`assert` 等字典载荷可带 `timeout_ms` / `retries` 做单步覆盖（默认仍 15s / 重试 2 次）；
- 选择器可带 `fallbacks: [{by, selector}]`，运行时与主选择器一起按 **role > text > css** 排序逐个尝试（D-36）；
- `--inject-fault selector` 把第一个 `wait(selector)`/`assert` 步骤换成不存在的 `#__rpa_injected_fault__`，并把该步 timeout 压到 1500ms、retries=1（只为快速产失败截图，不影响其他步骤的 15s 默认）。