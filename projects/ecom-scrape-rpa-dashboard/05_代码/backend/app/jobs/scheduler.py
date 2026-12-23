# -*- coding: utf-8 -*-
"""L9 调度与运维（T27 / D-75~D-77）：APScheduler 双定时 + 失败重试 1 次 + alerts.jsonl。

两个 job（Asia/Shanghai）：
  collect  02:00  按 targets.yaml 的平台逐个跑 run_collect（任一平台失败算 job 失败）
  report   08:00  run_report（Excel 日报）
调度参数（D-77）：coalesce=True（错过多次只跑一次）、max_instances=1（禁重入）、misfire_grace_time=3600。
失败降级（D-76）：job 抛错 → 等 RETRY_DELAY_SEC（默认 300s = 5 分钟）重试 1 次 → 仍失败 → 写
  logs/alerts.jsonl 一行（level=error, job, run_id, reason）；每次失败各写一行，追加不覆盖。
重试采用「job 内原地等 5 分钟再试一次」：单机单线程语义最简单，且 max_instances=1 天然挡住重入。

入口：
  python -m app.jobs.scheduler                   # 常驻（compose 的 scheduler 容器）
  python -m app.jobs.scheduler --list-jobs       # 打印已注册 job 与下次触发时间（D-75 取证），退出
  python -m app.jobs.scheduler --once report     # 立即跑一次（走同一重试/告警链路，测试用）
  --retry-delay 秒（配合 --once 把 5 分钟改短做故障演练；env SCHEDULER_RETRY_DELAY_SEC 同效）
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime
from functools import partial

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import TZ, log_event, now_cn

RETRY_DELAY_SEC = float(os.getenv("SCHEDULER_RETRY_DELAY_SEC", "300"))
MISFIRE_GRACE_SEC = 3600

# D-77：三件套调度参数（注册 job 与 job_defaults 两处都显式给出，读回 job 属性可直接取证）
JOB_DEFAULTS = {"coalesce": True, "max_instances": 1, "misfire_grace_time": MISFIRE_GRACE_SEC}

# job 规格：id → (名称, cron 时, cron 分)
JOB_SPECS = {
    "collect": {"name": "daily_collect_0200", "hour": 2, "minute": 0},
    "report": {"name": "daily_report_0800", "hour": 8, "minute": 0},
}


# ---------------------------------------------------------------- 两个 job 的任务体
def job_collect():
    """02:00 采集：按 targets 的平台逐个跑（mock 模式只跑 mock 平台）。"""
    from app.config import load_targets
    from app.jobs.collect_job import run_collect

    results, errors = [], []
    for tp in load_targets().platforms:
        try:
            s = asyncio.run(run_collect(tp.platform))
            results.append(s.__dict__ if hasattr(s, "__dict__") else s)
        except Exception as e:  # noqa: BLE001 —— 单平台失败记下来，全部跑完再判 job 失败
            errors.append(f"{tp.platform}: {type(e).__name__}: {e}")
    if errors:
        raise RuntimeError("collect 失败: " + "; ".join(errors))
    return results


def job_report():
    """08:00 报表：生成 Excel 日报并登记 report_file。"""
    from app.jobs.report_job import run_report

    return run_report()


JOB_FUNCS = {"collect": job_collect, "report": job_report}


# ---------------------------------------------------------------- 告警 + 重试
def write_alert(job: str, reason: str, run_id=None) -> None:
    """D-76：写 logs/alerts.jsonl 一行；文件不可写 → 落 stderr 兜底（不静默）。"""
    try:
        log_event("alerts", level="error", job=job, run_id=run_id, reason=str(reason)[:500])
    except Exception as e:  # noqa: BLE001
        print(f"[ALERT] job={job} reason={reason} (写 alerts.jsonl 失败: {e})", file=sys.stderr)


def run_job_with_retry(job_name: str, fn, retry_delay: float | None = None):
    """跑一次；失败 → retry_delay 秒后重试 1 次；仍失败 → alerts.jsonl 写 error 行并上抛。"""
    delay = RETRY_DELAY_SEC if retry_delay is None else retry_delay
    try:
        out = fn()
        log_event("scheduler", event="JOB_OK", job=job_name)
        return out
    except Exception as e:  # noqa: BLE001
        first = f"{type(e).__name__}: {e}"
        log_event("scheduler", level="warn", event="JOB_FAILED_WILL_RETRY", job=job_name,
                  retry_in_sec=delay, error=first[:500])
        if delay > 0:
            time.sleep(delay)
        try:
            out = fn()
            log_event("scheduler", level="warn", event="JOB_RETRY_OK", job=job_name,
                      first_error=first[:300])
            return out
        except Exception as e2:  # noqa: BLE001
            reason = f"重试 1 次仍失败: {type(e2).__name__}: {e2}（首次: {first[:200]}）"
            write_alert(job_name, reason)
            log_event("scheduler", level="error", event="JOB_FAILED_FINAL", job=job_name,
                      reason=reason[:500])
            raise


# ---------------------------------------------------------------- 调度器装配
def build_scheduler(job_funcs: dict | None = None) -> BackgroundScheduler:
    """注册两个 cron job（带 JOB_DEFAULTS 三件套）。job_funcs 可注入替身做演练/测试。"""
    funcs = dict(JOB_FUNCS)
    if job_funcs:
        funcs.update(job_funcs)
    sched = BackgroundScheduler(timezone=TZ, job_defaults=dict(JOB_DEFAULTS))
    for job_id, spec in JOB_SPECS.items():
        sched.add_job(
            func=partial(run_job_with_retry, job_id, funcs[job_id]),
            trigger=CronTrigger(hour=spec["hour"], minute=spec["minute"], timezone=TZ),
            id=job_id,
            name=spec["name"],
            replace_existing=True,
            **JOB_DEFAULTS,
        )
    return sched


def _job_rows(sched: BackgroundScheduler) -> list[dict]:
    rows = []
    for j in sched.get_jobs():
        nrt = getattr(j, "next_run_time", None)
        rows.append({
            "id": j.id, "name": j.name, "trigger": str(j.trigger),
            "next_run_time": nrt.isoformat() if nrt else None,
            "coalesce": bool(j.coalesce), "max_instances": int(j.max_instances),
            "misfire_grace_time": j.misfire_grace_time,
        })
    return rows


def list_jobs() -> list[dict]:
    """起一个 paused 的调度器算出 next_run_time 后立即关掉（--list-jobs 用）。"""
    sched = build_scheduler()
    sched.start(paused=True)
    try:
        return _job_rows(sched)
    finally:
        sched.shutdown(wait=False)


# ---------------------------------------------------------------- 入口
def main(argv: list[str] | None = None) -> int:
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(prog="app.jobs.scheduler", description="L9 双定时调度（02:00 collect / 08:00 report）")
    ap.add_argument("--list-jobs", action="store_true", help="打印已注册 job 与下次触发时间后退出")
    ap.add_argument("--once", choices=["collect", "report"], default=None, help="立即跑一次（走重试/告警链路）")
    ap.add_argument("--retry-delay", type=float, default=None, help="覆盖重试等待秒数（默认 300）")
    a = ap.parse_args(argv)

    if a.list_jobs:
        rows = list_jobs()
        print(json.dumps({"event": "SCHEDULER_JOBS", "jobs": rows}, ensure_ascii=False, default=str))
        log_event("scheduler", event="SCHEDULER_JOBS", jobs=rows)
        return 0

    if a.once:
        try:
            out = run_job_with_retry(a.once, JOB_FUNCS[a.once], retry_delay=a.retry_delay)
            print(json.dumps({"ok": True, "job": a.once, "out": out}, ensure_ascii=False, default=str))
            return 0
        except Exception as e:  # noqa: BLE001
            print(json.dumps({"ok": False, "job": a.once, "error": f"{type(e).__name__}: {e}"},
                             ensure_ascii=False))
            return 1

    # 常驻模式
    sched = build_scheduler()
    sched.start()
    rows = _job_rows(sched)
    log_event("scheduler", event="SCHEDULER_START", jobs=rows)
    print(json.dumps({"event": "SCHEDULER_START", "jobs": rows, "started_at": now_cn().isoformat()},
                     ensure_ascii=False, default=str), flush=True)
    try:
        while True:
            time.sleep(60)
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        sched.shutdown(wait=False)
        log_event("scheduler", event="SCHEDULER_STOP")
    return 0


if __name__ == "__main__":
    sys.exit(main())