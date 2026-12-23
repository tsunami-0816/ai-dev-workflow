-- 最近一次 RPA 运行（拼在 /api/tasks 的 rpa 字段）
SELECT rf.name AS flow_name, rr.status, rr.steps_ok, rr.steps_total, rr.screenshot_dir
FROM rpa_run rr
JOIN rpa_flow rf ON rf.id = rr.flow_id
ORDER BY rr.id DESC
LIMIT 1