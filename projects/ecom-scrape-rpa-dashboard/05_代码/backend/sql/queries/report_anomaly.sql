-- 报表「异常清单」block1：当日价格突变（anomaly_flag=1）+ 上一有效价（LAG 窗口前推 1 天，T22）
SELECT platform, sku_id, title, price, prev_price,
       ROUND((price - prev_price) / NULLIF(prev_price, 0) * 100, 2) AS change_pct,
       anomaly_reason
FROM (
  SELECT s.platform, s.sku_id, p.title, s.captured_date, s.price, s.anomaly_flag, s.anomaly_reason,
         LAG(s.price) OVER (PARTITION BY s.platform, s.sku_id ORDER BY s.captured_date) AS prev_price
  FROM price_snapshot s
  LEFT JOIN product p ON p.id = s.product_id
  WHERE s.captured_date BETWEEN %(base)s AND %(d)s
) t
WHERE captured_date = %(d)s AND anomaly_flag = 1
ORDER BY ABS((price - prev_price) / NULLIF(prev_price, 0)) DESC, sku_id