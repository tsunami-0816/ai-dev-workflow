# -*- coding: utf-8 -*-
"""报表作业入口（L7 / T22 / T27 的 08:00 job 也调这里）。

薄封装：生成 Excel 日报；失败写 alert 日志后上抛（由调度层决定重试 1 次）。"""
from __future__ import annotations

from datetime import date

from app.config import log_event
from app.report.excel import generate_report


def run_report(run_date: date | None = None) -> dict:
    try:
        return generate_report(run_date)
    except Exception as e:  # noqa: BLE001 —— 先记告警再上抛：调度层按失败重试 1 次
        log_event("alerts", level="error", job="report", rule="report_failed",
                  detail=f"{type(e).__name__}: {e}"[:300])
        raise