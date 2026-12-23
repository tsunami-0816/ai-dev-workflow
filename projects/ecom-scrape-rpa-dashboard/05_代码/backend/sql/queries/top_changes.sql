-- TOP 变动（Q2 环比 / T21 / P0-02）：
-- 取数窗口 = [base, end]（base = start 前 1 天）→ LAG 在窗口内能拿到前值，days=1 也有涨跌；
-- 外层再裁回对比窗口 [start, end]；direction=up|down；按 |change_pct| 降序取 limit。
SELECT platform, sku_id, title, prev_price, curr_price,
       ROUND((curr_price - prev_price) / NULLIF(prev_price, 0) * 100, 2) AS change_pct
FROM (
  SELECT s.platform, s.sku_id, s.captured_date, p.title,
         s.price AS curr_price,
         LAG(s.price) OVER (PARTITION BY s.platform, s.sku_id ORDER BY s.captured_date) AS prev_price
  FROM price_snapshot s
  LEFT JOIN product p ON p.id = s.product_id
  WHERE s.captured_date BETWEEN %(base)s AND %(end)s
) t
WHERE captured_date BETWEEN %(start)s AND %(end)s
  AND prev_price IS NOT NULL
  AND (
    (%(direction)s = 'up'   AND curr_price > prev_price)
    OR (%(direction)s = 'down' AND curr_price < prev_price)
  )
ORDER BY ABS((curr_price - prev_price) / NULLIF(prev_price, 0)) DESC
LIMIT %(limit)s