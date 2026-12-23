# finebi_metric_mapping.md · 看板指标口径与 ECharts ↔ FineBI 对照（D-92 / T34）

> 诚实边界：**本项目没有使用过 FineBI**。本文件只做「我们这个看板每个视图的维度/度量/过滤/刷新口径」，
> 并给出**若把这套口径迁移到 FineBI，对应关系是什么**（JD 加分项「BI 可视化」的真实落点）。
> 任何人不得把本文件表述为「项目使用过 FineBI」。

## 1. 四视图 × 维度 / 度量 / 过滤 / 刷新

| 视图（路由） | 后端接口 | 维度 | 度量 | 过滤 / 参数 | 刷新与缓存 | ECharts 呈现 |
|---|---|---|---|---|---|---|
| 价格走势 `#/trend` | `GET /api/trend` | `date`（日）、`platform`、`sku_id` | `price`（元/2 位小数）、`sales_num`（件）、`anomaly_flag`（0/1） | 必填 `sku_id` + `platform ∈ {jd,tmall,pdd,douyin,mock}`、`days ∈ {7,30}`（枚举校验，非法→40001） | 前端首次进视图 + 筛选器 1s 防抖重新拉取；后端每 (接口,参数) 60s 内存 TTL（`common._cached`），响应带 `cached` | 折线（price）+ 红色散点（anomaly_flag=1 的价格点） |
| 平台对比 `#/compare` | `GET /api/platform-compare` | `platform`、`date`（默认当日）、可选 `category` | `sku_count`、`avg_price`、`min_price`、`max_price`、`sum_sales` | `date` 必填 YYYY-MM-DD、`category` 可选（无品类数据时返回空数组，不造数） | 同上，60s TTL | 分组柱状图（均价/最低/最高）+ 销量柱 |
| 涨跌榜 `#/changes` | `GET /api/top-changes` | `sku_id`、`title`、`platform` | `prev_price`、`curr_price`、`change_pct = (curr-prev)/prev×100` | `days ∈ [1,90]`、`direction ∈ {up,down}`、`limit ∈ [1,50]`，越界→40001 | 同上，60s TTL | 横向条形图（涨跌幅%） |
| 采集健康度 `#/health` | `GET /api/health` | `date`（series 按日）、可选 `platform` | `success_rate`、`blocked_rate`、`p95_latency_ms`、`req_cnt` | `days ∈ {1,7,30}`、`platform` 可选 | 同上，60s TTL；数据来自 `antibot_metrics` 现算 | 折线（成功率/封禁率双轴）+ P95 折线 |

数据源（口径唯一事实源，均在后端 SQL 中）：

- 价格类：`price_snapshot`（`uk_platform_sku_date`，只由 `app/clean/pipeline.py` 唯一入口写入）与日聚合 `agg_daily_platform`。
- 健康度：`antibot_metrics`（每次请求含重试各 1 行；成功率 = `SUM(blocked_flag=0 AND http_status BETWEEN 200 AND 299)/COUNT(*)`，分母含重试）。
- 对应 SQL：`backend/sql/queries/trend.sql`、`platform_compare.sql`、`top_changes.sql`、`health_daily.sql`、`agg_*.sql`。
- 统一响应：`{code, message, data, trace_id, env, cached?}`；`env = mock|real`（mock 数据来自本地 mock 站点，非真实电商采集）。

## 2. 指标定义（FineBI 里要建的量）

| 指标名 | 定义式 | 粒度 | 备注 |
|---|---|---|---|
| 商品均价 | `AVG(price_snapshot.price)` | 日 × 平台（或 × SKU） | `price` 已剔除拦截行；`imputed=1` 为缺价沿用行，报表中单独说明 |
| 在架 SKU 数 | `COUNT(DISTINCT sku_id)` | 日 × 平台 | 来自清洗通过的 `price_snapshot` |
| 销量合计 | `SUM(sales_num)` | 日 × 平台 | `sales_num` 为解析后的件数（"1.3万+人付款"→13000） |
| 涨跌幅 | `(curr_price - prev_price) / prev_price × 100` | SKU × 日 | 上一有效快照价；`|Δ| > 30%` 时 `anomaly_flag=1`（标记不拦截） |
| 异常数 | `SUM(anomaly_flag)` | 日 × 平台 | 同款跨平台由 `same_group_id` 聚合 |
| 采集成功率 | `SUM(http_status 2xx AND blocked_flag=0)/COUNT(*)` | 日 × 平台 | 分母含重试；HTTP 200 但命中风控页算失败 |
| 封禁率 | `SUM(blocked_flag=1)/COUNT(*)` | 日 × 平台 | `block_reason ∈ rate_limit/captcha/login_redirect/keyword` |
| P95 延迟 | `PERCENTILE_CONT(0.95)` on `latency_ms` | 日（× 平台） | 看板 `/api/health` 与报表同口径 |
| 清洗拦截率 | `blocked / total` | 日 | 来自 `clean_report`（另有 `clean_issue` 逐条明细） |

## 3. ECharts ↔ FineBI 迁移对照

| 看板当前（ECharts + Vue 3，自研） | 若在 FineBI 实现 | 说明 |
|---|---|---|
| Vue 路由四视图 | FineBI「仪表板」+ 4 个组件页签 | 组件可拖拽成同样 2×2 布局 |
| `/api/trend` 折线+散点 | 折线图组件，维度 `date`，指标 `price`，第二指标 `anomaly_flag` 做点标记 | 过滤组件绑 `sku_id`、`platform`、时间范围 7/30 天 |
| `/api/platform-compare` 柱状图 | 柱状图，维度 `platform`，指标均价/最低/最高/销量 | 日期用下拉过滤；`category` 作可选过滤 |
| `/api/top-changes` 条形图 | 明细表 + 条形图，按 `change_pct` 排序取 TopN | 过滤器 `direction`、`limit`；FineBI 可直接做 TopN 计算字段 |
| `/api/health` 双轴折线 | 组合图：折线（成功率/封禁率）+ 折线（P95），维度 `date`，平台过滤 | `req_cnt` 用卡片图 |
| 后端 60s 缓存 + 手动刷新按钮 | FineBI 数据集定时抽取（建议 1 小时）或直连实时 | 看板是当天随采集刷新的近实时视图；FineBI 更偏定时数据集 |
| 前端三态（loading/ready/empty/error）+ 顶部 mock 黄条 | FineBI 无「mock 环境」概念，需在数据集名称/组件标题标注 `[MOCK]` | 诚实边界同样要保留 |
| 数据源：MySQL 只读账号 `ecom_ro` + `sql/queries/*.sql` | FineBI 建 JDBC 数据连接用 `ecom_ro`，SQL 数据集直接复用同一批 SQL | 迁 FineBI 只需换可视化层，口径 SQL 原样复用 |

## 4. 与项目其它产物的关系

- Excel 日报（`backend/app/report/excel.py`，5 sheet）与看板**同源**：`price_snapshot` + `agg_daily_platform` + `antibot_metrics`；
  透视汇总公式（COUNTIF/AVERAGEIF/SUMIFS/COUNTIFS/VLOOKUP）与 FineBI 计算字段一一对应。
- 验收指标（架构 §11）：C02 成功率、C03 限速（P95 延迟取自同一 `antibot_metrics`）。
- 未使用 FineBI 的替代证明：看板与 SQL 均可本地复现（`docker compose up -d` → 5187 四视图；Excel 由 `cli report` 生成）。