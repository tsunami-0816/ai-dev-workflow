-- 任务运行记录（L8 #5 /api/tasks）
SELECT t.id AS task_id, t.name, t.platform, r.status, r.`cursor`,
       r.started_at, r.finished_at, r.snapshot_cnt, r.error
FROM task_run r
JOIN task t ON t.id = r.task_id
ORDER BY r.id DESC
LIMIT %(limit)s