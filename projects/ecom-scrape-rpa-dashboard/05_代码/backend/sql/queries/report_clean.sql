-- 报表「清洗后明细」sheet：当日 price_snapshot join product（T22 / D-57）
SELECT ps.platform, ps.sku_id, p.title, p.category, p.shop, p.url,
       ps.list_price, ps.price, ps.sales_tag, ps.sales_num, ps.imputed, ps.anomaly_flag,
       ps.anomaly_reason, ps.captured_date, ps.crawled_at
FROM price_snapshot ps
JOIN product p ON p.id = ps.product_id
WHERE ps.captured_date = %(d)s
ORDER BY ps.platform ASC, ps.sku_id ASC