# -*- coding: utf-8 -*-
"""L7 Excel 日报（T22 / D-57~D-63）：5 sheet + 公式 + 条件格式 + 图表 + report_file 登记。

固定顺序：原始明细 → 清洗后明细 → 透视汇总 → 异常清单 → 趋势。
ADR-07：公式只写不写缓存值（openpyxl 不写 <v>），打开/重算时由 Excel 或 LibreOffice 计算（T23 取证）。
透视汇总的公式一律整列引用「清洗后明细」：明细为空时返回 0 而不是 #REF（D-58）。
"""
from __future__ import annotations

import json
import os
import time
from datetime import date, timedelta

import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app import db
from app.config import log_event, now_cn, settings, today_cn

SHEETS = ["原始明细", "清洗后明细", "透视汇总", "异常清单", "趋势"]
CLEAN = "'清洗后明细'"

# 透视汇总 固定锚点（recalc_check / reconcile_check 按此读单元格，改版式必须同步）
CELL_TOTAL_ROWS = "B5"     # 当日清洗后总行数
CELL_ANOMALY = "B6"        # 异常数（anomaly_flag=1）
CELL_AVG_ALL = "B7"        # 全平台均价
ROW_PLAT_HDR = 11          # 「二、按平台汇总」表头行
ROW_PLAT_START = 12        # 平台数据起始行（A=平台 B=商品数 C=均价 D=总销量 E=异常数 F=上一日均价 G=涨跌%）
PREV_COL = 10              # J=平台 K=上一日均价（VLOOKUP 小表，表头同样在 ROW_PLAT_HDR）

# 清洗后明细列（1-based）
COL_CLEAN_PLATFORM = 1
COL_CLEAN_PRICE = 8        # H
COL_CLEAN_SALES = 10       # J
COL_CLEAN_ANOMALY = 12     # L
COL_CLEAN_PREV = 16        # P
COL_CLEAN_CHG = 17         # Q

HEADER_FILL = PatternFill("solid", fgColor="DDEBF7")
RED_FILL = PatternFill("solid", fgColor="FFC7CE")
RED_FONT = Font(color="9C0006")
HEADER_FONT = Font(bold=True)
TITLE_FONT = Font(bold=True, size=12)
NOTE_FONT = Font(italic=True, color="808080")
LINK_FONT = Font(color="0563C1", underline="single")
PRICE_FMT = '"¥"#,##0.00'
PCT_FMT = '0.00'

REPORT_FILE_UPSERT_SQL = (
    "INSERT INTO report_file "
    "(run_date, path, status, sheets_json, rows_json, elapsed_ms, byte_size) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s) "
    "ON DUPLICATE KEY UPDATE path=VALUES(path), status=VALUES(status), sheets_json=VALUES(sheets_json), "
    "rows_json=VALUES(rows_json), elapsed_ms=VALUES(elapsed_ms), byte_size=VALUES(byte_size), "
    "created_at=CURRENT_TIMESTAMP"
)


# ---------------------------------------------------------------- 小工具
def _header(ws, row: int, headers: list[str], col: int = 1) -> None:
    for i, h in enumerate(headers):
        c = ws.cell(row=row, column=col + i, value=h)
        c.font = HEADER_FONT
        c.fill = HEADER_FILL
        c.alignment = Alignment(vertical="center")


def _title(ws, row: int, text: str) -> None:
    ws.cell(row=row, column=1, value=text).font = TITLE_FONT


def _note(ws, row: int, text: str) -> None:
    ws.cell(row=row, column=1, value=text).font = NOTE_FONT


def _autosize(ws, min_width: int = 10, max_width: int = 42) -> None:
    widths: dict[int, int] = {}
    for row in ws.iter_rows():
        for c in row:
            v = c.value
            if v is None:
                continue
            s = str(v)
            if s.startswith("="):
                continue
            w = sum(2 if ord(ch) > 127 else 1 for ch in s) + 2
            widths[c.column] = max(widths.get(c.column, 0), w)
    for col, w in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = max(min_width, min(w, max_width))


def _link(ws, row: int, col: int, url: str | None) -> None:
    if not url:
        return
    c = ws.cell(row=row, column=col)
    c.hyperlink = url
    c.font = LINK_FONT


def _f(v) -> float | None:
    """Decimal / str → float（写入 openpyxl 前统一，None 保持 None）。"""
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- sheet 1 原始明细
RAW_COLS = ["platform", "sku_id", "title", "shop", "url", "raw_price_text", "price",
            "raw_sales_text", "sales_num", "captured_date", "crawled_at", "cleaned_flag"]


def _sheet_raw(wb: Workbook, raw_rows: list[dict]) -> int:
    ws = wb.create_sheet(SHEETS[0])
    _header(ws, 1, RAW_COLS)
    for i, r in enumerate(raw_rows, start=2):
        ws.cell(row=i, column=1, value=r["platform"])
        ws.cell(row=i, column=2, value=r["sku_id"])
        ws.cell(row=i, column=3, value=r["title"])
        ws.cell(row=i, column=4, value=r["shop"])
        ws.cell(row=i, column=5, value=r["url"])
        ws.cell(row=i, column=6, value=r["raw_price_text"])
        ws.cell(row=i, column=7, value=_f(r["price"])).number_format = PRICE_FMT
        ws.cell(row=i, column=8, value=r["raw_sales_text"])
        ws.cell(row=i, column=9, value=r["sales_num"])
        ws.cell(row=i, column=10, value=str(r["captured_date"]))
        ws.cell(row=i, column=11, value=r["crawled_at"])
        ws.cell(row=i, column=12, value=int(r["cleaned_flag"]))
        _link(ws, i, 5, r["url"])
    ws.freeze_panes = "A2"
    _autosize(ws)
    return len(raw_rows)


# ---------------------------------------------------------------- sheet 2 清洗后明细
CLEAN_COLS = ["platform", "sku_id", "title", "category", "shop", "url", "list_price", "price",
              "sales_tag", "sales_num", "imputed", "anomaly_flag", "anomaly_reason",
              "captured_date", "crawled_at", "prev_price", "change_pct"]


def _sheet_clean(wb: Workbook, clean_rows: list[dict], prev_prices: dict) -> int:
    ws = wb.create_sheet(SHEETS[1])
    _header(ws, 1, CLEAN_COLS)
    for i, r in enumerate(clean_rows, start=2):
        prev = _f(prev_prices.get((r["platform"], r["sku_id"])))
        ws.cell(row=i, column=1, value=r["platform"])
        ws.cell(row=i, column=2, value=r["sku_id"])
        ws.cell(row=i, column=3, value=r["title"])
        ws.cell(row=i, column=4, value=r["category"] or "未分类")
        ws.cell(row=i, column=5, value=r["shop"])
        ws.cell(row=i, column=6, value=r["url"])
        ws.cell(row=i, column=7, value=_f(r["list_price"])).number_format = PRICE_FMT
        ws.cell(row=i, column=8, value=_f(r["price"])).number_format = PRICE_FMT
        ws.cell(row=i, column=9, value=r["sales_tag"])
        ws.cell(row=i, column=10, value=r["sales_num"])
        ws.cell(row=i, column=11, value=int(r["imputed"]))
        ws.cell(row=i, column=12, value=int(r["anomaly_flag"]))
        ws.cell(row=i, column=13, value=r["anomaly_reason"])
        ws.cell(row=i, column=14, value=str(r["captured_date"]))
        ws.cell(row=i, column=15, value=r["crawled_at"])
        ws.cell(row=i, column=16, value=prev).number_format = PRICE_FMT
        # Q 涨跌幅%：公式（无前值时留空，不参与条件格式）
        c = ws.cell(row=i, column=COL_CLEAN_CHG,
                    value=f'=IF(ISNUMBER($P{i}),ROUND(($H{i}-$P{i})/$P{i}*100,2),"")')
        c.number_format = PCT_FMT
        _link(ws, i, 6, r["url"])
    last = len(clean_rows) + 1
    if last >= 2:
        # D-60：涨幅 >20% 红底（只应用到数据末行，空值不标红）
        ws.conditional_formatting.add(
            f"Q2:Q{last}",
            CellIsRule(operator="greaterThan", formula=["20"], fill=RED_FILL, font=RED_FONT),
        )
    ws.freeze_panes = "A2"
    _autosize(ws)
    return len(clean_rows)


# ---------------------------------------------------------------- sheet 3 透视汇总
def _sheet_pivot(wb: Workbook, run_date: date, clean_rows: list[dict],
                 prev_plat: list[dict]) -> dict:
    ws = wb.create_sheet(SHEETS[2])
    ws["A1"] = "统计日期"
    ws["B1"] = str(run_date)
    ws["C1"] = "数据环境"
    ws["D1"] = "mock 环境" if settings().mock_mode else "real"
    ws["E1"] = "生成时间"
    ws["F1"] = now_cn().strftime("%Y-%m-%d %H:%M:%S")
    for k in ("A1", "C1", "E1"):
        ws[k].font = HEADER_FONT

    # 一、总览指标（公式）
    _title(ws, 3, "一、总览指标（公式实时引用「清洗后明细」整列）")
    _header(ws, 4, ["指标", "值", "公式说明"])
    ws["A5"] = "当日清洗后总行数"
    ws["B5"] = f"=COUNTIF({CLEAN}!$L:$L,0)+COUNTIF({CLEAN}!$L:$L,1)"
    ws["C5"] = "COUNTIF(anomaly_flag,0)+COUNTIF(anomaly_flag,1)"
    ws["A6"] = "异常数（anomaly_flag=1）"
    ws["B6"] = f"=COUNTIF({CLEAN}!$L:$L,1)"
    ws["C6"] = "COUNTIF(anomaly_flag,1)"
    ws["A7"] = "全平台均价"
    ws["B7"] = f'=IFERROR(ROUND(AVERAGEIF({CLEAN}!$H:$H,">0"),2),0)'
    ws["B7"].number_format = PRICE_FMT
    ws["C7"] = 'AVERAGEIF(price,">0")'

    # 二、按平台汇总（公式）+ 右侧 J:K 上一日平台均价小表（VLOOKUP 用）
    _title(ws, 10, "二、按平台汇总（公式；上一日均价经 VLOOKUP 取右侧小表）")
    _header(ws, ROW_PLAT_HDR, ["平台", "商品数", "均价", "总销量", "异常数",
                               "上一日均价", "较上日涨跌%"])
    _header(ws, ROW_PLAT_HDR, ["平台", "上一日均价"], col=PREV_COL)

    plats = sorted({r["platform"] for r in clean_rows} | {r["platform"] for r in prev_plat})
    prev_end = ROW_PLAT_START + max(len(prev_plat), 1) - 1
    for i, r in enumerate(prev_plat or [{"platform": "（无上一日数据）", "avg_price": None}], start=ROW_PLAT_START):
        ws.cell(row=i, column=PREV_COL, value=r["platform"])
        c = ws.cell(row=i, column=PREV_COL + 1, value=_f(r["avg_price"]))
        c.number_format = PRICE_FMT

    for i, p in enumerate(plats, start=ROW_PLAT_START):
        ws.cell(row=i, column=1, value=p)
        ws.cell(row=i, column=2, value=f"=COUNTIF({CLEAN}!$A:$A,$A{i})")
        ws.cell(row=i, column=3,
                value=f"=IFERROR(ROUND(AVERAGEIF({CLEAN}!$A:$A,$A{i},{CLEAN}!$H:$H),2),0)").number_format = PRICE_FMT
        ws.cell(row=i, column=4, value=f"=SUMIFS({CLEAN}!$J:$J,{CLEAN}!$A:$A,$A{i})")
        ws.cell(row=i, column=5, value=f"=COUNTIFS({CLEAN}!$A:$A,$A{i},{CLEAN}!$L:$L,1)")
        ws.cell(row=i, column=6,
                value=f"=IFERROR(VLOOKUP($A{i},$J${ROW_PLAT_START}:$K${prev_end},2,FALSE),0)").number_format = PRICE_FMT
        ws.cell(row=i, column=7,
                value=f"=IFERROR(ROUND(($C{i}-$F{i})/IF($F{i}=0,1,$F{i})*100,2),0)").number_format = PCT_FMT

    # 三~五、pandas pivot_table（值）——品类缺失归入「未分类」，不丢行（D-59）
    row = ROW_PLAT_START + max(len(plats), 1) + 1
    if clean_rows:
        df = pd.DataFrame([{"platform": r["platform"], "category": r["category"] or "未分类",
                            "price": _f(r["price"])} for r in clean_rows])
        for title, aggfunc, fmt in (("三、平台×品类 均价透视（pandas pivot_table mean）", "mean", PRICE_FMT),
                                    ("四、平台×品类 商品数透视（pandas pivot_table count）", "count", None),
                                    ("五、平台×品类 最低价透视（pandas pivot_table min）", "min", PRICE_FMT)):
            pv = df.pivot_table(index="platform", columns="category", values="price", aggfunc=aggfunc)
            pv = pv.round(2) if aggfunc != "count" else pv.astype(int)
            _title(ws, row, title)
            row += 1
            _header(ws, row, ["platform"] + [str(c) for c in pv.columns])
            for idx, (plat, vals) in enumerate(pv.iterrows(), start=row + 1):
                ws.cell(row=idx, column=1, value=str(plat))
                for j, v in enumerate(vals.tolist(), start=2):
                    if pd.isna(v):
                        val = None
                    elif aggfunc == "count":
                        val = int(v)
                    else:
                        val = float(v)
                    c = ws.cell(row=idx, column=j, value=val)
                    if fmt:
                        c.number_format = fmt
            row = row + len(pv) + 2
    else:
        _note(ws, row, "当日无清洗后数据（当日数据为空）——透视表为空")
        row += 2

    ws.column_dimensions["A"].width = 22
    _autosize(ws, max_width=24)
    ws.freeze_panes = "A2"
    return {"platforms": len(plats), "pivot_rows": row}


# ---------------------------------------------------------------- sheet 4 异常清单
def _sheet_anomaly(wb: Workbook, anomaly_rows: list[dict], issue_rows: list[dict]) -> int:
    ws = wb.create_sheet(SHEETS[3])
    _title(ws, 1, "一、价格突变异常（anomaly_flag=1，标记不拦截）")
    _header(ws, 2, ["platform", "sku_id", "title", "price", "prev_price", "change_pct", "anomaly_reason"])
    r = 3
    for a in anomaly_rows:
        ws.cell(row=r, column=1, value=a["platform"])
        ws.cell(row=r, column=2, value=a["sku_id"])
        ws.cell(row=r, column=3, value=a["title"])
        ws.cell(row=r, column=4, value=_f(a["price"])).number_format = PRICE_FMT
        ws.cell(row=r, column=5, value=_f(a["prev_price"])).number_format = PRICE_FMT
        ws.cell(row=r, column=6, value=_f(a["change_pct"])).number_format = PCT_FMT
        ws.cell(row=r, column=7, value=a["anomaly_reason"])
        r += 1
    if not anomaly_rows:
        _note(ws, r, "（当日无价格突变异常）")
        r += 1

    r += 1
    _title(ws, r, "二、清洗拦截明细（clean_issue，拦在 price_snapshot 之外）")
    r += 1
    _header(ws, r, ["platform", "sku_id", "rule", "field", "raw_value", "detail"])
    r += 1
    for it in issue_rows:
        ws.cell(row=r, column=1, value=it["platform"])
        ws.cell(row=r, column=2, value=it["sku_id"])
        ws.cell(row=r, column=3, value=it["rule"])
        ws.cell(row=r, column=4, value=it["field"])
        ws.cell(row=r, column=5, value=it["raw_value"])
        ws.cell(row=r, column=6, value=it["detail"])
        r += 1
    if not issue_rows:
        _note(ws, r, "（当日无清洗拦截）")
        r += 1

    ws.freeze_panes = "A3"
    _autosize(ws)
    return len(anomaly_rows), len(issue_rows)


# ---------------------------------------------------------------- sheet 5 趋势
def _pick_top5(trend_rows: list[dict], run_date: date) -> list[str]:
    """按当日销量降序取 TOP5（销量为空/0 的排后），同销量按 sku_id。"""
    today_sales: dict[str, int] = {}
    for r in trend_rows:
        if str(r["captured_date"]) == str(run_date):
            today_sales[r["sku_id"]] = int(r["sales_num"] or 0)
    return [k for k, _ in sorted(today_sales.items(), key=lambda kv: (-kv[1], kv[0]))[:5]]


def _sheet_trend(wb: Workbook, run_date: date, trend_rows: list[dict],
                 plat_agg: list[dict]) -> int:
    ws = wb.create_sheet(SHEETS[4])
    start = run_date - timedelta(days=6)
    dates = sorted({str(r["captured_date"]) for r in trend_rows})
    top5 = _pick_top5(trend_rows, run_date)

    _title(ws, 1, f"一、TOP5 商品近 7 日价格（窗口 {start} ~ {run_date}；按当日销量取 TOP5）")
    _header(ws, 2, ["date"] + (top5 or ["（无商品）"]))
    price_map = {(str(r["captured_date"]), r["sku_id"]): _f(r["price"]) for r in trend_rows}
    row = 3
    for d in dates:
        ws.cell(row=row, column=1, value=d)
        for j, sku in enumerate(top5, start=2):
            c = ws.cell(row=row, column=j, value=price_map.get((d, sku)))
            c.number_format = PRICE_FMT
        row += 1
    if not dates:
        _note(ws, 3, "（窗口内无近 7 日数据）")
        row = 4

    chart_row = row + 1
    if len(dates) >= 2 and top5:
        chart = LineChart()
        chart.title = "TOP5 商品近 7 日价格"
        chart.y_axis.title = "价格(元)"
        chart.x_axis.title = "日期"
        chart.height = 8
        chart.width = 16
        data = Reference(ws, min_col=2, max_col=1 + len(top5), min_row=2, max_row=2 + len(dates))
        cats = Reference(ws, min_col=1, min_row=3, max_row=2 + len(dates))
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(cats)
        ws.add_chart(chart, "H2")
    else:
        _note(ws, chart_row, "数据点不足 2 个：只写单点不画线（D-61）")
        chart_row += 1

    # 二、平台均价 BarChart（当日）
    r2 = chart_row + 1
    _title(ws, r2, "二、平台均价（当日，与看板 /api/platform-compare 同源：price_snapshot 聚合）")
    r2 += 1
    _header(ws, r2, ["platform", "avg_price"])
    r2 += 1
    first_plat_row = r2
    for a in plat_agg:
        ws.cell(row=r2, column=1, value=a["platform"])
        ws.cell(row=r2, column=2, value=_f(a["avg_price"])).number_format = PRICE_FMT
        r2 += 1
    if plat_agg:
        bar = BarChart()
        bar.title = "平台均价"
        bar.y_axis.title = "均价(元)"
        bar.height = 8
        bar.width = 14
        data = Reference(ws, min_col=2, min_row=r2 - len(plat_agg) - 1, max_row=r2 - 1)
        cats = Reference(ws, min_col=1, min_row=first_plat_row, max_row=r2 - 1)
        bar.add_data(data, titles_from_data=True)
        bar.set_categories(cats)
        ws.add_chart(bar, "H20")
    else:
        _note(ws, r2, "（当日无平台聚合数据）")

    ws.freeze_panes = "A3"
    _autosize(ws)
    return len(dates) * max(len(top5), 1)


# ---------------------------------------------------------------- 对外主入口
def _upsert_report_file(run_date: date, path: str, status: str, sheets: list[str],
                        rows: dict, elapsed_ms: int, byte_size: int | None) -> None:
    db.execute(REPORT_FILE_UPSERT_SQL, (
        run_date, path[:255], status, json.dumps(sheets, ensure_ascii=False),
        json.dumps(rows, ensure_ascii=False), elapsed_ms, byte_size,
    ), pool="rw")


def report_path(run_date: date) -> str:
    return str(settings().report_dir / f"ecom_report_{run_date:%Y%m%d}.xlsx")


def generate_report(run_date: date | None = None) -> dict:
    """生成当日 Excel 日报 → 落 data/reports/ → 登记 report_file；失败写 status=failed 并上抛。"""
    run_date = run_date or today_cn()
    t0 = time.monotonic()
    path = report_path(run_date)
    log_event("report", event="REPORT_START", run_date=str(run_date))
    rows_json: dict = {}
    try:
        params = {"d": run_date}
        raw_rows = db.query(db.read_sql("report_raw"), params, pool="rw")
        clean_rows = db.query(db.read_sql("report_clean"), params, pool="rw")
        prev = db.query(db.read_sql("clean_prev_prices"), params, pool="rw")
        prev_prices = {(r["platform"], r["sku_id"]): r["price"] for r in prev}
        prev_plat = db.query(db.read_sql("report_prev_platform_avg"),
                             {"d": run_date - timedelta(days=1)}, pool="rw")
        anomaly_rows = db.query(db.read_sql("report_anomaly"),
                                {"d": run_date, "base": run_date - timedelta(days=1)}, pool="rw")
        issue_rows = db.query(db.read_sql("report_issues"), params, pool="rw")
        trend_rows = db.query(db.read_sql("report_trend"),
                              {"d": run_date, "start": run_date - timedelta(days=6)}, pool="rw")
        plat_agg = db.query(db.read_sql("report_platform_agg"), params, pool="rw")

        wb = Workbook()
        wb.remove(wb.active)  # 去掉默认 Sheet，5 个 sheet 顺序即 SHEETS
        rows_json["原始明细"] = _sheet_raw(wb, raw_rows)
        rows_json["清洗后明细"] = _sheet_clean(wb, clean_rows, prev_prices)
        pv = _sheet_pivot(wb, run_date, clean_rows, prev_plat)
        rows_json["透视汇总"] = pv["platforms"]
        n_anom, n_issue = _sheet_anomaly(wb, anomaly_rows, issue_rows)
        rows_json["异常清单"] = n_anom + n_issue
        rows_json["趋势"] = _sheet_trend(wb, run_date, trend_rows, plat_agg)

        # T32 / D-86：每个 sheet 页脚统一标注数据环境（mock 数据不得说成真实采集）
        env_text = ("mock 环境（MOCK_MODE=1，数据来自本地 mock 站点，非真实电商采集）"
                    if settings().mock_mode == 1 else "real 环境（真实采集）")
        footer_text = f"ecom-scrape-rpa-dashboard · {env_text} · 统计日期 {run_date} · 生成时间 {now_cn().strftime('%Y-%m-%d %H:%M:%S')}"
        for ws in wb.worksheets:
            ws.oddFooter.center.text = footer_text
            ws.oddFooter.center.size = 8
            ws.oddFooter.center.color = "ED7D31" if settings().mock_mode == 1 else "595959"

        settings().report_dir.mkdir(parents=True, exist_ok=True)
        try:
            wb.save(path)
        except Exception:  # noqa: BLE001 —— 写盘失败（被占用/磁盘）重试 1 次（架构 L7）
            time.sleep(1)
            wb.save(path)
        byte_size = os.path.getsize(path)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        _upsert_report_file(run_date, path, "ok", SHEETS, rows_json, elapsed_ms, byte_size)
        out = {"run_date": str(run_date), "status": "ok", "path": path, "sheets": SHEETS,
               "rows": rows_json, "elapsed_ms": elapsed_ms, "byte_size": byte_size}
        log_event("report", event="REPORT_DONE", **out)
        return out
    except Exception as e:  # noqa: BLE001
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        try:
            _upsert_report_file(run_date, path, "failed", SHEETS, rows_json, elapsed_ms, None)
        except Exception:  # noqa: BLE001 —— 失败登记写不进去也不能盖掉根因
            pass
        log_event("report", level="error", event="REPORT_FAILED", run_date=str(run_date),
                  error=f"{type(e).__name__}: {e}"[:500])
        raise


def platform_block_rows(ws) -> dict[str, int]:
    """读回「透视汇总」平台块：{平台: 行号}（recalc_check / reconcile_check 共用）。"""
    out: dict[str, int] = {}
    r = ROW_PLAT_START
    while True:
        v = ws.cell(row=r, column=1).value
        if not v:
            break
        out[str(v)] = r
        r += 1
    return out