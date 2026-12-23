# field_dictionary.md · 字段字典（D-93 / 报表 5 sheet + 接口 + 核心表）

> 口径来源：`app/report/excel.py`（报表列定义）、`app/api/main.py`（接口字段）、`sql/init/01_schema.sql`（14 张表）。
> 环境标注：mock 模式下 API 响应带 `env="mock"`、Excel 每个 sheet 页脚与「透视汇总!D1」标注「mock 环境」；真实采集为 `real`。

## 1. Excel 日报（`backend/data/reports/ecom_report_YYYYMMDD.xlsx`，5 个 sheet 顺序固定）

### Sheet 1 原始明细（`RAW_COLS`，数据从第 2 行起）

| 列 | 字段 | 含义 / 口径 |
|---|---|---|
| A | `platform` | 平台枚举 `jd / tmall / pdd / douyin / mock` |
| B | `sku_id` | 平台商品 ID（mock 形如 `mo100000` / `jd100000`） |
| C | `title` | 抓到的原始标题（未归一化） |
| D | `shop` | 店铺名 |
| E | `url` | 商品链接（单元格带超链接） |
| F | `raw_price_text` | 价格原文（`¥1,234.00` / `面议` / `--`）——脏值原文保留 |
| G | `price` | 解析后价格（数值 2 位）；脏值为空，**不编造** |
| H | `raw_sales_text` | 销量原文（`1.3万+人付款` / `--`） |
| I | `sales_num` | 解析后销量件数（`1.3万+人付款`→13000；`--`→空） |
| J | `captured_date` | 采集业务日 `YYYY-MM-DD` |
| K | `crawled_at` | 抓取时间（Asia/Shanghai） |
| L | `cleaned_flag` | 是否已被清洗 `0/1`（1 = 已处理） |

### Sheet 2 清洗后明细（`CLEAN_COLS`）

| 列 | 字段 | 含义 / 口径 |
|---|---|---|
| A | `platform` | 平台 |
| B | `sku_id` | 商品 ID |
| C | `title` | 归一化前标题（去空白） |
| D | `category` | 品类（来自 `targets.yaml`；无则「未分类」） |
| E | `shop` | 店铺 |
| F | `url` | 链接 |
| G | `list_price` | 划线价（stg 无此字段，恒空，不编造） |
| H | `price` | 清洗后价格（数值，2 位） |
| I | `sales_tag` | 销量文案（`raw_sales_text`） |
| J | `sales_num` | 销量件数 |
| K | `imputed` | 缺价沿用标记：`1` = price 为空但沿用上一有效价（不等同真实采集价） |
| L | `anomaly_flag` | 突变标记：`1` = 较上一有效快照涨跌超 30%（**标记不拦截**） |
| M | `anomaly_reason` | 突变原因文本（如 `+45.0% > 30%`） |
| N | `captured_date` | 业务日 |
| O | `crawled_at` | 抓取时间 |
| P | `prev_price` | 上一有效快照价（用于对比，可能为空） |
| Q | `change_pct` | 涨跌幅公式列 `=ROUND((H-P)/P,4)`（P 为空则空）；条件格式：Q>0.2（涨 >20%）红底 |

### Sheet 3 透视汇总

| 位置 | 内容 / 公式 |
|---|---|
| B/D 顶部 | 标题与 `D1` 环境标注：`mock 环境` 或 `real 环境`（mock 时橙色底 ED7D31） |
| 第 11 行表头 | `platform` 及透视列（按品类透视均价/计数等） |
| 第 12 行起平台行 | A=平台；B/C 等为公式：`COUNTIF`（SKU 数）、`AVERAGEIF`（均价）、`SUMIFS`（销量合计）、`COUNTIFS`；E/F/G/H 列用 `VLOOKUP` 对上一日平台均价小表（J:K）取 `prev_avg`，`G=ROUND((F-... )/...,4)` 计算平台均价涨跌%（列位以实际生成文件为准，自动化测试 `test_excel.py` 校验） |
| 右侧小表 | `platform | avg_price`（上一日平台均价，VLOOKUP 数据源） |

### Sheet 4 异常清单

| 列 | 字段 | 含义 |
|---|---|---|
| 1 | `platform` | 平台 |
| 2 | `sku_id` | 商品 ID |
| 3 | `title` | 标题 |
| 4 | `price` | 当日价 |
| 5 | `prev_price` | 上一有效价 |
| 6 | `change_pct` | 涨跌幅%（>30% 或 <-30% 入列） |
| 7 | `anomaly_reason` | 原因 |

另含「清洗拦截明细」表块（同 sheet 下方）：`platform, sku_id, rule, field, raw_value, detail`，`rule ∈ required / required_price / range / enum / duplicate / unexpected`。

### Sheet 5 趋势

- 上半区：`date` + Top5 商品价格列（`_pick_top5` 按销量/价格口径取前 5），对应 **LineChart**（价格走势）。
- 下半区：`platform | avg_price` 平台均价表 + **BarChart**（平台对比）。
- 页脚：`ecom-scrape-rpa-dashboard · mock 环境… · 统计日期 · 生成时间`（5 sheet 统一）。

## 2. 只读 API 字段（`/api/*`，统一包 `{code, message, data, trace_id, env, cached?}`）

| 接口 | data 字段 | 说明 |
|---|---|---|
| `GET /api/trend?sku_id&platform&days=7\|30` | `[{date, price, sales_num, anomaly_flag}]` | 按日价格走势；缺 `sku_id`/非法 platform/days → `code=40001`；SKU 无数据 → `40401` |
| `GET /api/platform-compare?date&category?` | `[{platform, sku_count, avg_price, min_price, max_price, sum_sales}]` | 平台对比；坏日期 `40001` |
| `GET /api/top-changes?days&direction=up\|down&limit` | `[{sku_id, title, platform, prev_price, curr_price, change_pct}]` | 涨跌榜；`days∈[1,90]`、`limit∈[1,50]` |
| `GET /api/health?days=1\|7\|30&platform?` | `{success_rate, blocked_rate, p95_latency_ms, req_cnt, series:[{date, platform?, success_rate, blocked_rate, p95_latency_ms}]}` | 采集健康度（`antibot_metrics` 聚合） |
| `GET /api/tasks?limit=1..50` | 最近任务列表：run 状态/平台/时间/`rpa` 结构（可为 null） | 任务观测 |
| 错误码 | `40001` 参数非法；`40401` 无数据；`50301` DB 未就绪/不可用（HTTP 503） | 响应头带 `X-Trace-Id`，与 `logs/api.jsonl` 可串联 |

## 3. 核心表字段（14 张：`task` / `task_run` / `task_run_item` / `stg_price_item` / `raw_page` / `product` / `price_snapshot` / `clean_report` / `clean_issue` / `antibot_metrics` / `agg_daily_platform` / `report_file` / `rpa_flow` / `rpa_run`）

| 表 | 关键字段 | 写入方 / 约束 |
|---|---|---|
| `task` | `name, platform, cron, config_hash, version` | `ensure_task`；配置变 → version+1 |
| `task_run` | `task_id, status(ok/partial/failed/interrupted), cursor(JSON), snapshot_cnt, error, started_at, finished_at` | `collect_job` |
| `task_run_item` | `run_id, platform, sku_id, status(ok/fail), reason, at` | 每 SKU 一行，只追加语义 upsert |
| `stg_price_item` | `run_id, platform, sku_id, title, shop, url, url_hash, raw_price_text, price, raw_sales_text, sales_num, captured_date, crawled_at, cleaned_flag` | 唯一键 `(run_id, platform, sku_id)`；原始+解析双列 |
| `raw_page` | `platform, url, url_hash, body_path, http_status, byte_size, run_id, crawled_at` | 抓取 HTML 落盘 `data/raw/<platform>/<YYYYMMDD>/<hash>.html` |
| `product` | `platform, sku_id, title, title_norm, shop, category, url, url_hash, same_group_id, first_seen_at, last_seen_at` | 唯一键 `(platform, sku_id)` |
| `price_snapshot` | `product_id, platform, sku_id, price, list_price, sales_tag, sales_num, imputed, anomaly_flag, anomaly_reason, run_id, captured_date, crawled_at` | **唯一写入口 `clean/pipeline.py`**；唯一键 `(platform, sku_id, captured_date)`；按月分区 |
| `clean_report` | `run_date, status(ok/failed), total, passed, blocked, imputed, anomaly, reasons_json, elapsed_ms` | 每日 1 行 upsert |
| `clean_issue` | `run_date, platform, sku_id, rule, field, raw_value, detail` | 拦截明细；同日重跑先清后写 |
| `antibot_metrics` | `platform, url, http_status, latency_ms, wait_ms, via_proxy, cookie_state, blocked_flag, block_reason, retry_no, run_id, at, finished_at` | 每次请求（含重试）追加一行；`at`=发起时刻 |
| `agg_daily_platform` | `stat_date, platform, sku_count, avg_price, sum_sales, req_cnt, success_cnt, blocked_cnt, p95_latency_ms` | `cli agg --date` 由 `build_agg` 生成 |
| `report_file` | `run_date, path, status(ok/failed), sheets_json, rows_json, elapsed_ms, byte_size` | `cli report` upsert；失败也登记 failed |
| `rpa_flow` | 流程名/版本/DSL/启用标记 | **待 T11–T14 落地**（表已建，暂无写入方） |
| `rpa_run` | `flow_id, status, screenshot_dir, log_path, 步骤耗时` | **待 T11–T14 落地** |

## 4. 归一口径速查（`app/clean/normalize.py`，解析层与清洗层同源）

| 输入 | 归一结果 |
|---|---|
| `¥1,299.00` / `1299元` / `1,299` | `1299.0` |
| `面议` / `--` / 空 | `None`（绝不编造；无历史 → `required_price` 拦截，有历史 → 沿用 + `imputed=1`） |
| `1.3万+人付款` | `sales_num=13000, sales_unit='万'` |
| `3200+人付款` | `sales_num=3200, sales_unit='件'` |
| 标题含 `【…】`/`包邮`/`秒杀`/`官方旗舰店`/`限时特价`/`正品促销`/`折扣` | `title_norm` 去掉营销词 + 全半角统一 + 空白折叠 |
| 范围红线 | `0.01 ≤ price ≤ 99999`；`sales_num ≥ 0`；标题长度 ≤255 |
| 突变阈值 | `|price-prev|/prev > 30%` → `anomaly_flag=1`（恰好 30% 不标） |