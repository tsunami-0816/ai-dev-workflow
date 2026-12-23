# -*- coding: utf-8 -*-
"""T23 / D-64：Excel 公式重算取证 + 4 项对账（总行数 / 平台分布 / 异常数 / 均价）。

做什么：
  1. 取 data/reports/ecom_report_YYYYMMDD.xlsx，复制到临时目录；
  2. 重算公式（引擎优先级：LibreOffice headless → 本机 Excel COM 兜底），另存一份带缓存值的副本；
  3. openpyxl(data_only=True) 读回「透视汇总」的公式结果；
  4. 与 MySQL 聚合（sql/queries/report_totals.sql / report_platform_agg.sql）逐项比 → 差异清单。
为什么要有它：openpyxl 只写公式不写缓存值（ADR-07），「公式可重算」必须用机器证据（C09 / D-64）。

退出码：0 差异 0 条；1 有差异；2 报表文件/参数问题；3 重算引擎缺失（LibreOffice 与 Excel 都没有）。

用法：
  py -3.11 scripts/recalc_check.py --date 2026-12-23
  py -3.11 scripts/recalc_check.py --date 2026-12-23 --engine excel
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app import db  # noqa: E402
from app.config import today_cn  # noqa: E402
from app.report import excel as rx  # noqa: E402

FLOAT_TOL = 0.011  # 均价保留 2 位小数，容差取 0.011 避免浮点表示误差


class EngineMissing(Exception):
    """LibreOffice / Excel 都不可用（退出码 3，不静默通过 —— D-64 降级要求）。"""


# ---------------------------------------------------------------- 重算引擎
def find_soffice() -> str | None:
    env = os.getenv("SOFFICE_PATH")
    if env and Path(env).exists():
        return env
    for name in ("soffice", "soffice.exe", "libreoffice"):
        w = shutil.which(name)
        if w:
            return w
    for p in (r"C:\Program Files\LibreOffice\program\soffice.exe",
              r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
              "/usr/bin/soffice", "/usr/local/bin/soffice",
              "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if Path(p).exists():
            return p
    return None


def _recalc_soffice(soffice: str, src: Path, outdir: Path) -> Path:
    """LibreOffice headless 转一份 xlsx：openpyxl 写出的公式没有缓存值，LO 装载时必然重算。"""
    subprocess.run(
        [soffice, "--headless", "--norestore", "--convert-to", "xlsx", "--outdir", str(outdir), str(src)],
        capture_output=True, text=True, timeout=240,
    )
    out = outdir / src.name
    if not out.exists():
        raise EngineMissing(f"soffice 未产出重算文件（outdir={outdir}）")
    return out


def _recalc_excel(src: Path, dst: Path) -> Path:
    """本机 Microsoft Excel COM 重算（LibreOffice 缺失时的兜底引擎）。"""
    try:
        import pythoncom  # noqa: F401
        import win32com.client
    except Exception as e:  # noqa: BLE001
        raise EngineMissing(f"pywin32 不可用: {e}") from e
    try:
        import pythoncom
        pythoncom.CoInitialize()
        xl = win32com.client.DispatchEx("Excel.Application")
    except Exception as e:  # noqa: BLE001
        raise EngineMissing(f"Excel COM 不可用: {e}") from e
    xl.Visible = False
    xl.DisplayAlerts = False
    try:
        wb = xl.Workbooks.Open(str(src), UpdateLinks=0, ReadOnly=False)
        xl.CalculateFull()
        wb.SaveAs(str(dst), FileFormat=51)
        wb.Close(SaveChanges=False)
    finally:
        xl.Quit()
        try:
            pythoncom.CoUninitialize()
        except Exception:  # noqa: BLE001
            pass
    if not dst.exists():
        raise EngineMissing("Excel 重算未产出文件")
    return dst


def recalc_copy(xlsx: Path, engine: str = "auto") -> tuple[str, Path, Path]:
    """复制并重算 xlsx。返回 (engine_used, recalc_path, tmpdir)；调用方负责清理 tmpdir。"""
    tmpdir = Path(tempfile.mkdtemp(prefix="ecom_recalc_"))
    src = tmpdir / "in" / xlsx.name
    src.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(xlsx, src)

    if engine in ("auto", "soffice"):
        soffice = find_soffice()
        if soffice:
            outdir = tmpdir / "out"
            outdir.mkdir()
            return "soffice", _recalc_soffice(soffice, src, outdir), tmpdir
        if engine == "soffice":
            shutil.rmtree(tmpdir, ignore_errors=True)
            raise EngineMissing("指定了 --engine soffice，但本机未找到 LibreOffice（SOFFICE_PATH 可指定路径）")

    # auto 兜底 / 显式 excel
    dst = tmpdir / "out" / xlsx.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        return "excel_com", _recalc_excel(src, dst), tmpdir
    except EngineMissing:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise


# ---------------------------------------------------------------- 读回 + 对账
def read_excel_values(recalc_path: Path) -> dict:
    """读「透视汇总」重算后的值：B5 总行数 / B6 异常数 / B7 全平台均价 / 平台块 B,C,E。"""
    import openpyxl

    wb = openpyxl.load_workbook(recalc_path, data_only=True)
    ws = wb[rx.SHEETS[2]]

    def _num(v):
        if v is None or v == "":
            return 0
        return float(v)

    out = {
        "total_rows": int(round(_num(ws[rx.CELL_TOTAL_ROWS].value))),
        "anomaly": int(round(_num(ws[rx.CELL_ANOMALY].value))),
        "avg_all": round(_num(ws[rx.CELL_AVG_ALL].value), 2),
        "platforms": {},
    }
    for plat, r in rx.platform_block_rows(ws).items():
        out["platforms"][plat] = {
            "count": int(round(_num(ws.cell(row=r, column=2).value))),
            "avg": round(_num(ws.cell(row=r, column=3).value), 2),
            "anomaly": int(round(_num(ws.cell(row=r, column=5).value))),
        }
    return out


def db_values(run_date) -> dict:
    tot = db.query(db.read_sql("report_totals"), {"d": run_date}, pool="rw")[0]
    plats = db.query(db.read_sql("report_platform_agg"), {"d": run_date}, pool="rw")
    return {
        "total_rows": int(tot["total_rows"] or 0),
        "anomaly": int(tot["anomaly_cnt"] or 0),
        "avg_all": round(float(tot["avg_price"] or 0), 2),
        "platforms": {
            p["platform"]: {
                "count": int(p["sku_count"] or 0),
                "avg": round(float(p["avg_price"] or 0), 2),
                "anomaly": int(p["anomaly_cnt"] or 0),
            }
            for p in plats
        },
    }


def _eq_count(a, b) -> bool:
    return int(a) == int(b)


def _eq_float(a, b) -> bool:
    return abs(float(a) - float(b)) <= FLOAT_TOL


def compare_four(xl: dict, dbb: dict) -> list[dict]:
    """4 项对账（C09）：总行数 / 平台分布 / 异常数 / 均价。返回 items（每项带 ok）。"""
    items: list[dict] = []

    def add(name: str, a, b, ok: bool):
        items.append({"item": name, "excel": a, "db": b, "ok": bool(ok)})

    add("总行数", xl["total_rows"], dbb["total_rows"], _eq_count(xl["total_rows"], dbb["total_rows"]))
    for p in sorted(set(xl["platforms"]) | set(dbb["platforms"])):
        x = xl["platforms"].get(p, {}).get("count", 0)
        d = dbb["platforms"].get(p, {}).get("count", 0)
        add(f"平台分布:{p}", x, d, _eq_count(x, d))
    add("异常数", xl["anomaly"], dbb["anomaly"], _eq_count(xl["anomaly"], dbb["anomaly"]))
    add("均价(全平台)", xl["avg_all"], dbb["avg_all"], _eq_float(xl["avg_all"], dbb["avg_all"]))
    for p in sorted(set(xl["platforms"]) | set(dbb["platforms"])):
        x = xl["platforms"].get(p, {}).get("avg", 0)
        d = dbb["platforms"].get(p, {}).get("avg", 0)
        add(f"均价:{p}", x, d, _eq_float(x, d))
    return items


def _parse_date(s: str | None):
    if not s:
        return today_cn()
    return datetime.strptime(s, "%Y-%m-%d").date()


def main(argv: list[str] | None = None) -> int:
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description="C09 重算对账：Excel 公式重算结果 vs MySQL")
    ap.add_argument("--date", default=None, help="报表日期 YYYY-MM-DD（默认今天）")
    ap.add_argument("--engine", default="auto", choices=["auto", "soffice", "excel"])
    ap.add_argument("--file", default=None, help="直接指定 xlsx 路径（默认 data/reports/ecom_report_YYYYMMDD.xlsx）")
    a = ap.parse_args(argv)
    run_date = _parse_date(a.date)
    xlsx = Path(a.file) if a.file else Path(rx.report_path(run_date))
    if not xlsx.exists():
        print(json.dumps({"ok": False, "error": f"报表文件不存在: {xlsx}"}, ensure_ascii=False))
        return 2

    t0 = time.monotonic()
    tmpdir = None
    try:
        engine, recalc_path, tmpdir = recalc_copy(xlsx, a.engine)
    except EngineMissing as e:
        print(json.dumps({"ok": False, "error": str(e), "code": "ENGINE_MISSING",
                          "hint": "装 LibreOffice（SOFFICE_PATH 指到 soffice）或本机 Excel + pywin32"},
                         ensure_ascii=False))
        return 3
    try:
        xl = read_excel_values(recalc_path)
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)

    dbb = db_values(run_date)
    items = compare_four(xl, dbb)
    diffs = [it for it in items if not it["ok"]]
    out = {
        "ok": not diffs,
        "run_date": str(run_date),
        "file": str(xlsx),
        "engine": engine,
        "items": items,
        "diffs": diffs,
        "elapsed_ms": int((time.monotonic() - t0) * 1000),
    }
    print(json.dumps(out, ensure_ascii=False, default=str))
    return 0 if not diffs else 1


if __name__ == "__main__":
    sys.exit(main())