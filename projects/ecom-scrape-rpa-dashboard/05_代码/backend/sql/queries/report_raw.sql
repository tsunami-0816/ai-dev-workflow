-- 报表「原始明细」sheet：当日 stg 全量（原文 + 解析值），按 crawled_at 升序（T22 / D-57）
SELECT platform, sku_id, title, shop, url, raw_price_text, price, raw_sales_text, sales_num,
       captured_date, crawled_at, cleaned_flag
FROM stg_price_item
WHERE captured_date = %(d)s
ORDER BY crawled_at ASC, id ASC