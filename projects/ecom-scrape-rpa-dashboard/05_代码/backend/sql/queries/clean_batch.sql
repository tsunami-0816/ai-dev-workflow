-- 清洗取批（L5 第 0 步 / T18）：当日 stg 全量（原文 + 解析值），按 crawled_at 升序。
-- 批内 (platform, sku_id) 重复不在这里去重：由 clean/rules.py 的 duplicate 规则判定并记 clean_issue。
SELECT id, run_id, platform, sku_id, title, shop, url, url_hash,
       raw_price_text, price, raw_sales_text, sales_num, captured_date, crawled_at
FROM stg_price_item
WHERE captured_date = %(d)s
ORDER BY crawled_at ASC, id ASC