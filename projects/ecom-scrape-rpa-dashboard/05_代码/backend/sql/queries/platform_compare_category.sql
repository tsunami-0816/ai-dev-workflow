-- 平台对比带品类筛选（category? 传了才用这条，实时从 price_snapshot join product）
SELECT ps.platform,
       COUNT(*) AS sku_count,
       ROUND(AVG(ps.price), 2) AS avg_price,
       MIN(ps.price) AS min_price,
       MAX(ps.price) AS max_price,
       COALESCE(SUM(ps.sales_num), 0) AS sum_sales
FROM price_snapshot ps
JOIN product p ON p.id = ps.product_id
WHERE ps.captured_date = %(date)s
  AND p.category = %(category)s
GROUP BY ps.platform
ORDER BY ps.platform