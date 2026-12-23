-- 采集健康度按日按平台（Q3 P95 行号法 / L8 #4 /api/health）
-- 成功率口径（C02）：blocked_flag=0 AND http_status 2xx / 全部请求（含重试）
SELECT dt AS `date`, platform, req_cnt, success_cnt, blocked_cnt, p95_latency_ms
FROM (
  SELECT DATE(`at`) AS dt, platform,
         COUNT(*) AS req_cnt,
         SUM(CASE WHEN blocked_flag = 0 AND http_status BETWEEN 200 AND 299 THEN 1 ELSE 0 END) AS success_cnt,
         COALESCE(SUM(blocked_flag), 0) AS blocked_cnt,
         MAX(CASE WHEN rn = CEIL(0.95 * cnt) THEN latency_ms END) AS p95_latency_ms
  FROM (
    SELECT `at`, platform, http_status, latency_ms, blocked_flag,
           ROW_NUMBER() OVER (PARTITION BY DATE(`at`), platform ORDER BY latency_ms) AS rn,
           COUNT(*) OVER (PARTITION BY DATE(`at`), platform) AS cnt
    FROM antibot_metrics
    WHERE `at` >= %(start_dt)s AND `at` < %(end_dt)s
      AND (%(platform)s IS NULL OR platform = %(platform)s)
  ) x
  GROUP BY DATE(`at`), platform
) y
ORDER BY dt, platform