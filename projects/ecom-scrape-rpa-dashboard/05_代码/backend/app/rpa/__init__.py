"""L4 RPA 补采链路（T11~T14 / D-29~D-38）。

- loader.py  RPA 流程 DSL 校验（9 种动作 / assert.expect / 选择器 by / scroll 上限 / 禁裸 sleep）+ rpa_flow 版本入库
- actions.py 9 种动作的 Playwright 执行原语（显式等待、选择器优先级 role > text > css）
- engine.py  顺序执行、每步 timeout + 重试、失败截图与上下文快照、rpa_run 记账、抽取结果写入 stg

红线：RPA 抽取结果只写 stg_price_item（与 L3 同一写入函数），绝不直接写 price_snapshot（ADR-10）。
"""