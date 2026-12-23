-- 报表对账用：当日按平台 行数 / 均价 / 异常数（reconcile_check 的 MySQL 侧，T23 / D-65）
SELECT platform, COUNT(*) AS sku_count, ROUND(AVG(price), 2) AS avg_price,
       COALESCE(SUM(anomaly_flag), 0) AS anomaly_cnt
FROM price_snapshot
WHERE captured_date = %(d)s
GROUP BY platform
ORDER BY platform