-- 报表「透视汇总」上一日平台均价（供 VLOOKUP，T22 / D-58）
SELECT platform, ROUND(AVG(price), 2) AS avg_price
FROM price_snapshot
WHERE captured_date = %(d)s
GROUP BY platform
ORDER BY platform