# 前端四视图浏览器走查记录（5B · T25 / D-73 / D-74）

> 走查日期：2026-12-24 01:30–01:55（Asia/Shanghai）
> 环境：宿主 Windows · `vite dev` 127.0.0.1:5187（`/api` 反代 8094）· 宿主 `uvicorn app.api.main:app` 8094 · MySQL 3310（`MOCK_MODE=1`）· Chromium（Playwright 1.48 headless，1280×900，`locale=zh-CN`，`timezone=Asia/Shanghai`）
> 数据：2026-12-24 当日 5 平台（jd/tmall/pdd/douyin/mock）各 108 条 `price_snapshot`，`agg_daily_platform` 5 行；12-22/23 mock 各 108 条历史（用于 7 日走势 / TOP 变动前值）
> 脚本：`05_代码/backend/scripts/frontend_walkthrough.py`（只读验收，不改库、不改代码）
> 证据：`05_代码/docs/walkthrough/*.png`（10 张全页截图）+ `walkthrough_result.json`

## 1. 结论

`py -3.11 scripts/frontend_walkthrough.py` → **10/10 用例 PASS，OVERALL_OK=True，rc=0**。
D-73（4 视图路由 + 出图有数）与 D-74（三态 + 503 顶条不白屏）已具备可复现证据 → 映射表回填 ✅。

## 2. 用例与结果

| # | 用例 | 入口 | 期望 | 实测 | 截图 |
|---|---|---|---|---|---|
| 01 | 价格走势（默认 jd/jd100000，近 7 日） | `#/trend` | ready + 图表 canvas + mock 黄条 | ready，canvas=1，`bannerMock=true`（MOCK_MODE=1 文案），无 503 条 | `01_trend.png` |
| 01b | 价格走势（mock/mo100000，近 7 日多日） | `#/trend?sku_id=mo100000&platform=mock&days=7` | ready + 3 日折线（12-22/23/24）+ 下拉选中 mo100000/mock | ready，canvas=1，`selectValues=["mo100000","mock"]`，折线 49.9→59.9→60.9 | `01b_trend_mock_7d.png` |
| 02 | 平台对比（默认今天=2026-12-24） | `#/compare` | ready + 柱图 + 表 5 行 + StatTile | ready，canvas=1，5 行（douyin/jd/mock/pdd/tmall 各 108 SKU），覆盖平台 5 / SKU 540 / 加权均价 ¥157.56 | `02_compare.png` |
| 03 | TOP 变动（涨幅榜 10 条） | `#/changes` | ready + 10 行 + 「涨幅 TOP」 | ready，10 行（mo100336 +32.45% 居首），红色涨色 | `03_changes.png` |
| 03b | 涨幅 → 跌幅切换（防抖 1s 后重拉） | `#/changes` 点「跌幅榜」 | ready + 10 行 + 「跌幅 TOP」 | 点击后 ~2.6s 变 ready，10 行（mo100203 −38.28% 居首），标题「跌幅 TOP」 | `03b_changes_down.png` |
| 04 | 采集健康度 | `#/health` | ready + 7 日曲线 canvas | ready，canvas=1；成功率 50.0%、封禁率 0.0%、P95 47ms、请求 48；series 含 12-23 / 12-24 | `04_health.png` |
| 05 | loading 态（拦截 `platform-compare` 延迟 2.5s） | `#/compare?date=2026-12-24` | 加载中… | `.state-loading` 文本「加载中…」 | `05_loading_compare.png` |
| 06 | empty 态（无数据日期） | `#/compare?date=2026-12-01` | empty + 文案 | `__dataReadyState=empty`，`.state-empty`=「当日无数据，请先跑采集」 | `06_empty_compare.png` |
| 07 | error 态（不存在的 SKU → 后端 40401） | `#/trend?sku_id=NO_SUCH_SKU&platform=jd` | error + 文案 + 重试按钮 | `state=error`，`.state-error`=「加载失败：暂无该商品数据: jd/NO_SUCH_SKU」+ 重试 | `07_error_trend.png` |
| 08 | 断网（拦截 `/api/{trend,platform-compare,top-changes,health,tasks}` → `route.abort`） | `#/trend` | 503 顶条 + 重试按钮 + 不白屏（stub 兜底 + 黄条 + 出图） | `banner-503`「数据接口暂不可用（后端 5A 未就绪或该路由未实现）…当前展示本地 stub 数据。」+ 重试按钮；`banner-mock` 出现 stub 文案；canvas=1（stub 7 点折线，含 1 个异常点）；页面高度正常 | `08_offline_trend_503.png` |

## 3. 走查顺带发现并已修的 3 个问题（均已回归）

| 编号 | 级别 | 现象 | 根因 | 修复 | 回归 |
|---|---|---|---|---|---|
| Q-001 | P1 | API 进程运行中写入当日数据后：`/api/platform-compare?date=2026-12-24` 返回 `[]`、`/api/trend?sku_id=jd100000` 40401、`/api/health?days=7` 缺当日——重启 API 后全部正常 | `app/db.py` 连接 `autocommit=False`，`query()` 取完数**未 commit/rollback**；InnoDB REPEATABLE READ 下长连接事务快照停在第一次 SELECT，只读连接池永远读旧快照 | `query()` 末尾 `conn.commit()` 结束只读事务（1 行改动） | 重启 API 后 5 接口均返回 12-24 数据；`pytest -o addopts=""` → **98 passed in 15.66s**；走查 10/10 |
| Q-002 | P2 | ①走势页默认 SKU=架构样例 `100012043978`，下拉里没有任何采集出的 SKU → 首屏 40401 error 态；②平台对比默认日期 `new Date().toISOString()` 取 UTC，凌晨 0–8 点退成昨天，与后端 `today_cn()` 不一致 | 5B 早期按 §5.4 样例 JSON 写死 DEMO_SKUS / 用 UTC 取今天 | ①`TrendView.vue` 加 `SKU_OPTIONS`（jd100000/tm100000/pd100000/mo100000 采集 SKU 置前 + 保留样例 SKU 演示空/错态），平台下拉补 `mock`，默认 `jd100000`；②`CompareView.vue` 改本地时区拼 `YYYY-MM-DD` | `npm run build` rc=0（bundle `index-BLyQB7mJ.js`）；走查 01/01b/02 用例 PASS |
| Q-003 | P3 | ①平台对比右 Y 轴「120」贴边被裁（grid right=24 偏小）；②URL 传不在下拉列表里的 `sku_id`（如 `NO_SUCH_SKU`）时「商品」下拉框空白 | 图表 grid 右边距未给 3 位数刻度留宽；下拉选项静态列表 | 留档 deferred，归第 7 步联调/前端打磨批次 | — |

> 另：`04_health` 成功率 50.0% 系 12-23 仅 1 平台 mock 采集且旧样本成功 1/7 + 12-24 当日 5 平台 24/24 正常，为真实口径非缺陷。

## 4. 数据准备（本轮实跑，只为让看板有当日真数）

```
py -3.11 -m app.cli collect --platform jd|tmall|pdd|douyin|mock   # 各 run13–17 ok 4 页 120 条（对 mock_site 5190）
py -3.11 -m app.cli clean --date 2026-12-24   # total 630 passed 540 blocked 90 anomaly 4（含 RPA stg 30+120 条 mock 合并去重）
py -3.11 -m app.cli agg   --date 2026-12-24   # platforms 5 orphan_cnt 0
```

> `price_snapshot` 现：12-24 五平台各 108（共 540）；12-22/23 mock 各 108；历史样本不变（12-17/18/19 共 25）。
> RPA 12-24 的 30 条 stg 已随 `clean` 一并入库（mock 平台最终 108 条为 collect 120 条去重，sku 与 RPA 同构 mo100000…）。

## 5. 复现步骤

```powershell
# 1) 起依赖：ecom-mysql（3310）+ mock_site 5190（若采数）+ API 8094 + 前端 5187
docker start ecom-mysql
cd 05_代码\backend; py -3.11 -m uvicorn mock_site.app:app --host 127.0.0.1 --port 5190   # 采数用，可不开
py -3.11 -m uvicorn app.api.main:app --host 127.0.0.1 --port 8094
cd ..\frontend; npm run dev   # 127.0.0.1:5187，/api 反代 8094
# 2) 走查
cd ..\backend; py -3.11 scripts\frontend_walkthrough.py   # 期望 OVERALL_OK=True rc=0
# 3) 收尾：Py 停 8094/5190/5187 进程，docker stop ecom-mysql（或跑工作流 auto_cleanup.py）
```

## 6. 未覆盖（留给后续步骤）

- 未做生产 bundle（nginx 容器 5187）实测：本轮 dist 已重构建并通过 dev server 走查；镜像重建 + 容器走查留给第 6 步冒烟 / 第 7 步联调（顺带验证 `docker compose` 内 api 跑的是最新代码）。
- 未做真·停 API 进程的断网走查（本轮用浏览器层 `route.abort` 模拟网络失败）；第 9 步人工走查可补。
- 移动端/窄屏、真实平台（非 mock）数据展示：不在 T25 验收范围。