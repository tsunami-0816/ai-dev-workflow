# ecom-scrape-rpa-dashboard · 05_代码 README（D-88 / T34）

电商商品价格采集 → 清洗 → 可视化看板 / Excel 日报的一条本地可复现流水线。
**演示默认 mock 模式**（`MOCK_MODE=1`，请求指向本地 mock 站点 127.0.0.1:5190，不出网、不依赖真实账号）；
看板顶部黄条、API `env=mock`、Excel 页脚与 D1 单元格都会标注「mock 环境」。

## 1. 架构（一眼图）

```
 ┌──────────────┐   ┌───────────────────┐   ┌───────────────────┐   ┌──────────────────┐
 │ 调度 scheduler│──▶│ 采集 L1-L3         │──▶│ 清洗 L5            │──▶│ 查询/报表 L6-L8   │
 │ 02:00 collect │   │ adapters + antibot │   │ clean/pipeline.py  │   │ sql/queries/*.sql │
 │ 08:00 report  │   │ 令牌桶/UA/Cookie/   │   │ 必填→沿用→范围→枚举 │   │ API + Excel 5sheet│
 │ (APScheduler) │   │ 代理/退避 + 观测    │   │ →唯一→突变→同款聚合 │   │ + agg_daily       │
 └──────────────┘   └─────────┬─────────┘   └─────────┬─────────┘   └────────┬─────────┘
                              ▼                       ▼                      ▼
                     stg_price_item / raw_page   product / price_snapshot  agg_daily_platform
                     task_run(_item)             clean_report / clean_issue report_file
                     antibot_metrics（只追加）     ★price_snapshot 唯一写入口
                                                                              ▼
                                             前端 Vue3 + ECharts 四视图（nginx 5187 → /api 反代 8094）
                                             走势 / 平台对比 / 涨跌榜 / 采集健康度
```

- 唯一写入口：`price_snapshot` 只由 `app/clean/pipeline.py` 写（采集只落 `stg_price_item`，ADR-10）。
- 反爬五层 + 观测：`docs/antibot_strategy.md`；RPA 补采（L4，已落地）：`docs/rpa_flow.md`；指标口径：`docs/finebi_metric_mapping.md`；字段字典：`docs/field_dictionary.md`；运维手册：`ops.md`。

## 2. 目录

```
05_代码/
├── README.md / ops.md / docs/（finebi_metric_mapping / antibot_strategy / rpa_flow / field_dictionary）
├── backend/
│   ├── app/  adapters(5平台+mock) antibot(5层) clean(归一/规则/突变/管道) rpa(loader/actions/engine) api(5接口) jobs(采集/聚合/报表/prune/调度) report(Excel)
│   ├── flows/                  mock_price_scan.yaml（可实跑 6 步）/ jd_price_scan.yaml（5 步示例，未对真站执行）
│   ├── mock_site/app.py        本地 mock 电商站点（5 平台、分页、内嵌 JSON、inject=429|captcha|dirty）
│   ├── config/                 targets.yaml、sites.yaml（qps/并发/选择器/超时）
│   ├── sql/init/01_schema.sql  14 表；sql/queries/*.sql 查询口径
│   ├── scripts/                perf_probe.py / gen_dirty.py / seed_anomaly.py / recalc_check.py / reconcile_check.py
│   ├── tests/                  pytest 98 用例（adapter/clean/anomaly/dedupe/excel/api/rpa_dsl）
│   ├── Dockerfile  requirements.txt  .env（本机）  pytest.ini
│   └── data/（raw/reports/rpa_run） logs/（*.jsonl 脱敏留证）
├── frontend/  Vue3 + Vite + Pinia + ECharts（src/views 四视图；src/api client.ts 三态；nginx.conf）
│   └── Dockerfile  dist/（构建产物）
（docker-compose.yml 在项目根一层：<项目根>/docker-compose.yml，build context 指向 05_代码/backend 与 05_代码/frontend）
```

## 3. 运行（4 条启动命令，干净环境照做）

前置：Windows + `py -3.11`（3.13 不可用）、Node 22、Docker Desktop、本机有 `ecom-mysql` 容器（`docker start ecom-mysql`，端口 3310）。

```powershell
# ① 数据库（共用容器，已有库 ecom_scrape / 账号 root/root；首次或重建时初始化）
docker start ecom-mysql
cd 05_代码\backend; py -3.11 -m app.cli initdb --ensure-partitions

# ② mock 站点（可选：compose 的 mock profile 会随栈一起起；也可单独宿主起）
py -3.11 -m uvicorn mock_site.app:app --host 127.0.0.1 --port 5190

# ③ 一键起看板栈（api 8094 + scheduler + web 5187；首次或改依赖时加 --build）
cd <项目根>; $env:PIP_INDEX_URL="https://mirrors.ustc.edu.cn/pypi/simple/"
docker compose --profile mock up -d --build

# ④ 手动跑一轮数据（采集→清洗→聚合→报表）；定时任务 scheduler 已内置 02:00 collect / 08:00 report
cd 05_代码\backend; py -3.11 -m app.cli collect --platform mock; py -3.11 -m app.cli clean; py -3.11 -m app.cli agg; py -3.11 -m app.cli report --date <YYYY-MM-DD>
```

打开：`http://127.0.0.1:5187/`（四视图）；API 直连 `http://127.0.0.1:8094/api/health?days=7`；报表 `backend/data/reports/ecom_report_<YYYYMMDD>.xlsx`。

- 仅起基础设施：`docker compose up -d`（不含 mock_site；mock_site 需另起或用 `--profile mock`）。
- 独立 MySQL（不用本机 `ecom-mysql`）：`docker compose --profile standalone up -d`（3311:3306）。
- 停栈：`docker compose down`；夜间/自动推进轮收尾：`py -3.11 ..\..\scripts\auto_cleanup.py`（按端口表杀进程 + stop 容器）。
- 开发态前端：`cd frontend; npm ci --registry=https://registry.npmmirror.com; npm run build`（或 `npm run dev`）。
- 回归：`cd backend; py -3.11 -m pytest`（应 98 passed，不连库不出网；含 rpa_dsl 24 用例，用本地 HTML + 真实 Chromium）。
- 性能探针：`py -3.11 scripts/perf_probe.py`（需宿主 playwright + chromium；P95≤1500ms PASS）。
- RPA 补采（L4，需宿主 playwright + chromium，且先起 mock 站点 5190）：
  - 正常：`py -3.11 -m app.cli rpa --flow mock_price_scan` → 6/6 步、抽 30 条写 `stg_price_item`（`run_id=100000000+rpa_run.id`，不写 `price_snapshot`），截图 `data/rpa_run/run_<id>/list_loaded.png`
  - 故障演练（C08）：`py -3.11 -m app.cli rpa --flow mock_price_scan --inject-fault selector` → `rpa_run.status=failed` + `step_2_fail.png` + `step_2_fail.json`，退出码 1
  - DSL 非法：退出码 2，不写库、不开浏览器；`jd_price_scan` 仅作示例与校验，未对真站执行
- 样本脚本：`py -3.11 scripts/gen_dirty.py`（固定种子 50 脏 → blocked 47/50）；`py -3.11 scripts/seed_anomaly.py`（10 条突变 → 10/10）。
- 配置自检：`py -3.11 -m app.cli check-config`；排障见 `ops.md`（端口冲突/DB 未就绪/报表占用/mock 不可达提示）。

## 4. 合规边界（必须保留）

- 只采公开商品字段（标题/价格/销量文案/店铺/链接）；不采个人信息、不碰订单与账号数据。
- 限速 ≥1.5s/请求、并发 ≤4；不绕验证码、不破解登录、不伪造身份；被限流 → 30s 长冷却退避并如实记录失败率。
- 演示默认 mock 模式；真实模式仅在低频联调时手动 `MOCK_MODE=0` + 真实 Cookie，`env=real` 留痕可审计。
- 不外发消息、不做 `git push` / 发布；日志落盘前脱敏（Cookie/密码/token → `***`）。
- 文档不伪称使用过 FineBI（见 `docs/finebi_metric_mapping.md` 首段）；RPA 只对本地 mock 流程实跑，`jd_price_scan.yaml` 未对真实京东执行（见 `docs/rpa_flow.md` 首段与实测记录）。