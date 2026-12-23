-- 上一有效快照（缺价沿用 + 突变检测共用）：每个 (platform, sku_id) 在 captured_date 之前最近一条。
SELECT platform, sku_id, price
FROM (
  SELECT platform, sku_id, price,
         ROW_NUMBER() OVER (PARTITION BY platform, sku_id ORDER BY captured_date DESC, id DESC) AS rn
  FROM price_snapshot
  WHERE captured_date < %(d)s
) t
WHERE rn = 1