-- agg_daily_platform 的价格部分（按日按平台从 price_snapshot 聚合）
SELECT platform,
       COUNT(*) AS sku_count,
       ROUND(AVG(price), 2) AS avg_price,
       MIN(price) AS min_price,
       MAX(price) AS max_price,
       COALESCE(SUM(sales_num), 0) AS sum_sales
FROM price_snapshot
WHERE captured_date = %(d)s
GROUP BY platform