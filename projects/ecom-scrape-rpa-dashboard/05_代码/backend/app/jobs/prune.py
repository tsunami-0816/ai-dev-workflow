# -*- coding: utf-8 -*-
"""数据保留与清理（L9 / T30 / D-82；架构 §7.4）。

保留期（架构 §7.4 固定口径）：
  raw_page 文件 + 表行   30 天（`--days` 可调，默认 30）
  stg_price_item          7 天（按 captured_date）
  clean_issue            90 天（按 run_date）
  data/reports + report_file 90 天（先删文件再删表行）
  antibot_metrics       180 天（按 at）
  logs/*.jsonl           90 天（按文件 mtime）
  price_snapshot         永久（按年 DROP PARTITION，不在本脚本里删）

约定：
  - 默认 dry-run（只列清单，不删）；`--execute` 才真删。
  - 先删文件再删表行：文件删失败的那一行保留在表里，下次再试（不制造孤儿）。
  - 单表待删行数 > SAFE_LIMIT → 视为异常（多半是参数/日期写错）→ 整轮中止并写 alerts.jsonl。
  - delete 是幂等的：删完再跑一次清单应为 0。
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from pathlib import Path

from app import db
from app.config import log_event, settings, today_cn

RETENTION = {
    "stg_price_item": 7,
    "clean_issue": 90,
    "reports": 90,
    "report_file": 90,
    "antibot_metrics": 180,
    "logs": 90,
}
SAFE_LIMIT = 100_000
_BATCH = 500


def _cutoff(days: int) -> datetime:
    """保留期截止时刻：today - days 的 00:00（含当天，不用）。"""
    return datetime.combine(today_cn() - timedelta(days=days), time.min)


def _cutoff_date(days: int):
    return (today_cn() - timedelta(days=days))


def _raw_rows(raw_cut: datetime) -> list[dict]:
    return db.query(
        "SELECT id, body_path FROM raw_page WHERE crawled_at < %(c)s ORDER BY id",
        {"c": raw_cut}, pool="rw",
    )


def _count(sql: str, params: dict) -> int:
    rows = db.query(sql, params, pool="rw")
    return int(list(rows[0].values())[0] or 0)


def _delete_ids(table: str, ids: list[int]) -> int:
    """按 id 分批 DELETE（rw 账号有 DELETE 权限，见 db.create_accounts 注释）。"""
    total = 0
    for i in range(0, len(ids), _BATCH):
        chunk = ids[i:i + _BATCH]
        ph = ",".join(["%s"] * len(chunk))
        total += db.execute(f"DELETE FROM {table} WHERE id IN ({ph})", tuple(chunk), pool="rw")
    return total


def _report_files(report_cut_date) -> list[Path]:
    out: list[Path] = []
    rdir = settings().report_dir
    if not rdir.exists():
        return out
    for p in sorted(rdir.glob("ecom_report_*.xlsx")):
        stem = p.stem.replace("ecom_report_", "")
        try:
            d = datetime.strptime(stem, "%Y%m%d").date()
        except ValueError:
            continue
        if d < report_cut_date:
            out.append(p)
    return out


def _log_files(log_cut: datetime) -> list[Path]:
    out: list[Path] = []
    ldir = settings().log_dir
    if not ldir.exists():
        return out
    for p in sorted(ldir.glob("*.jsonl")):
        try:
            if datetime.fromtimestamp(p.stat().st_mtime) < log_cut:
                out.append(p)
        except OSError:
            continue
    return out


def run(days: int = 30, dry_run: bool = True) -> dict:
    """按保留期清理过期数据。默认 dry-run；返回各目标的待删/已删清单。"""
    raw_cut = _cutoff(days)
    c_stg = _cutoff_date(RETENTION["stg_price_item"])
    c_issue = _cutoff_date(RETENTION["clean_issue"])
    c_report = _cutoff_date(RETENTION["reports"])
    c_rf = _cutoff_date(RETENTION["report_file"])
    c_ab = _cutoff(RETENTION["antibot_metrics"])
    c_log = _cutoff(RETENTION["logs"])

    raw_rows = _raw_rows(raw_cut)
    rep_files = _report_files(c_report)
    log_files = _log_files(c_log)

    counts = {
        "raw_page_rows": len(raw_rows),
        "stg_price_item_rows": _count(
            "SELECT COUNT(*) AS c FROM stg_price_item WHERE captured_date < %(c)s", {"c": c_stg}),
        "clean_issue_rows": _count(
            "SELECT COUNT(*) AS c FROM clean_issue WHERE run_date < %(c)s", {"c": c_issue}),
        "report_files": len(rep_files),
        "report_file_rows": _count(
            "SELECT COUNT(*) AS c FROM report_file WHERE run_date < %(c)s", {"c": c_rf}),
        "antibot_metrics_rows": _count(
            "SELECT COUNT(*) AS c FROM antibot_metrics WHERE at < %(c)s", {"c": c_ab}),
        "log_files": len(log_files),
    }
    out: dict = {
        "dry_run": bool(dry_run),
        "days": days,
        "cutoffs": {
            "raw_page": str(raw_cut), "stg_price_item": str(c_stg), "clean_issue": str(c_issue),
            "reports": str(c_report), "report_file": str(c_rf),
            "antibot_metrics": str(c_ab), "logs": str(c_log),
        },
        "plan": counts,
        "deleted": {},
        "kept": {"raw_page_rows": 0, "report_file_rows": 0},
        "warnings": [],
        "aborted": False,
    }

    # 安全阀：单表待删超过上限 → 整轮中止，不删任何东西
    over = {k: v for k, v in counts.items() if v > SAFE_LIMIT}
    if over:
        out["aborted"] = True
        out["warnings"].append(f"超过单表上限 {SAFE_LIMIT}: {over}")
        log_event("alerts", level="error", rule="prune_aborted", detail=str(over)[:300])
        log_event("prune", event="PRUNE_ABORTED", dry_run=bool(dry_run), over=over)
        return out

    if dry_run:
        out["samples"] = {
            "raw_page": [r["body_path"] for r in raw_rows[:5]],
            "reports": [p.name for p in rep_files[:5]],
            "logs": [p.name for p in log_files[:5]],
        }
        log_event("prune", event="PRUNE_DRYRUN", days=days, plan=counts)
        return out

    # ---- 1) raw_page：先删文件；文件删不掉的行保留（下次再来），缺文件的行可删
    file_ok_ids: list[int] = []
    for r in raw_rows:
        p = Path(r["body_path"])
        if p.exists():
            try:
                p.unlink()
                file_ok_ids.append(int(r["id"]))
            except OSError as e:
                out["kept"]["raw_page_rows"] += 1
                if len(out["warnings"]) < 20:
                    out["warnings"].append(f"raw 文件删失败 {p.name}: {e}")
                continue
        else:
            file_ok_ids.append(int(r["id"]))
    out["deleted"]["raw_page_rows"] = _delete_ids("raw_page", file_ok_ids)

    # ---- 2) stg_price_item / clean_issue（按日期列）
    out["deleted"]["stg_price_item_rows"] = db.execute(
        "DELETE FROM stg_price_item WHERE captured_date < %(c)s", {"c": c_stg}, pool="rw")
    out["deleted"]["clean_issue_rows"] = db.execute(
        "DELETE FROM clean_issue WHERE run_date < %(c)s", {"c": c_issue}, pool="rw")

    # ---- 3) data/reports 文件 → report_file 行（文件删不掉的那天的表行保留）
    ok_dates: set = set()
    for p in rep_files:
        try:
            p.unlink()
            ok_dates.add(datetime.strptime(p.stem.replace("ecom_report_", ""), "%Y%m%d").date())
        except OSError as e:
            out["kept"]["report_file_rows"] += 1
            if len(out["warnings"]) < 20:
                out["warnings"].append(f"report 文件删失败 {p.name}: {e}")
    out["deleted"]["report_files"] = len(ok_dates)
    if ok_dates:
        ph = ",".join(["%s"] * len(ok_dates))
        out["deleted"]["report_file_rows"] = db.execute(
            f"DELETE FROM report_file WHERE run_date IN ({ph})", tuple(sorted(ok_dates)), pool="rw")
    else:
        out["deleted"]["report_file_rows"] = 0

    # ---- 4) antibot_metrics（按 at）
    out["deleted"]["antibot_metrics_rows"] = db.execute(
        "DELETE FROM antibot_metrics WHERE at < %(c)s", {"c": c_ab}, pool="rw")

    # ---- 5) logs/*.jsonl（按 mtime）
    n_log = 0
    for p in log_files:
        try:
            p.unlink()
            n_log += 1
        except OSError:
            pass
    out["deleted"]["log_files"] = n_log

    log_event("prune", event="PRUNE_DONE", days=days, deleted=out["deleted"], kept=out["kept"])
    return out