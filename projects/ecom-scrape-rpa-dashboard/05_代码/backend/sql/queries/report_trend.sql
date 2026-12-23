-- 报表「趋势」sheet：近 7 日（含当日）每平台每 SKU 日价 + 销量 + 标题（T22 / D-61）
SELECT s.platform, s.sku_id, p.title, s.captured_date, s.price, s.sales_num
FROM price_snapshot s
JOIN product p ON p.id = s.product_id
WHERE s.captured_date BETWEEN %(start)s AND %(d)s
ORDER BY s.captured_date ASC, s.sku_id ASC