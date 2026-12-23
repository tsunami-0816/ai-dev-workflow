-- 单品价格走势（L8 #1 /api/trend）
SELECT captured_date AS `date`, price, sales_num, anomaly_flag
FROM price_snapshot
WHERE platform = %(platform)s
  AND sku_id = %(sku_id)s
  AND captured_date BETWEEN %(start)s AND %(end)s
ORDER BY captured_date ASC