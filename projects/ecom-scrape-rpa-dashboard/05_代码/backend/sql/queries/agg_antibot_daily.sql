-- agg_daily_platform 的反爬指标部分（Q3 P95 行号法，按平台聚合）
SELECT platform,
       COUNT(*) AS req_cnt,
       SUM(CASE WHEN blocked_flag = 0 AND http_status BETWEEN 200 AND 299 THEN 1 ELSE 0 END) AS success_cnt,
       COALESCE(SUM(blocked_flag), 0) AS blocked_cnt,
       MAX(CASE WHEN rn = CEIL(0.95 * cnt) THEN latency_ms END) AS p95_latency_ms
FROM (
  SELECT platform, http_status, latency_ms, blocked_flag,
         ROW_NUMBER() OVER (PARTITION BY platform ORDER BY latency_ms) AS rn,
         COUNT(*) OVER (PARTITION BY platform) AS cnt
  FROM antibot_metrics
  WHERE `at` >= %(day_start)s AND `at` < %(day_end)s
) x
GROUP BY platform