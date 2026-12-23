-- 报表「异常清单」block2：当日清洗拦截明细 clean_issue（T22）
SELECT platform, sku_id, rule, field, raw_value, detail
FROM clean_issue
WHERE run_date = %(d)s
ORDER BY id ASC