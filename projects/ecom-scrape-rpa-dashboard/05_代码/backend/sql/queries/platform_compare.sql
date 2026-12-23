-- 平台对比（L8 #2 /api/platform-compare，默认走预聚合表）
SELECT platform, sku_count, avg_price, min_price, max_price, sum_sales
FROM agg_daily_platform
WHERE stat_date = %(date)s
ORDER BY platform