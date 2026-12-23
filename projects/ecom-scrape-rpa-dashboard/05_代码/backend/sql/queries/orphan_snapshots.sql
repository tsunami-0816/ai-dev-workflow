-- 孤儿快照检查（T21 / reconcile_check）：price_snapshot 找不到 product 的行数（必须为 0）
SELECT COUNT(*) AS orphan_cnt
FROM price_snapshot ps
LEFT JOIN product p ON p.id = ps.product_id
WHERE p.id IS NULL