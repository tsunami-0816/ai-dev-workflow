# WORKFLOW 自动迭代日志

> 每次自动迭代（`wf iterate start → finish/abort`）自动追加一行，只追加不改旧行。
> 人类可读口径：改了什么 / 为什么（证据）/ 涉及文件 / 校验结果 / commit / 回滚命令。
> 查记录：`wf history` 或直接看本文件；单条详情看对应 git commit（`git show <commit>`）。

| # | 时间 | 改了什么 | 为什么（证据） | 涉及文件 | 校验 | commit | 回滚命令 |
|---|---|---|---|---|---|---|---|
| IT-20261217-191342 | 2026-12-17 19:13 | README 亮点区补充自动迭代闭环说明（wf retro / wf iterate / wf history） | README 亮点区缺少自动迭代闭环说明（wf retro / wf iterate / wf history），新人看不出工作流会自我改进（证据：step5 自动迭代工具落地 609d374；wf retro 显示 111 条返工证据；规则 R12） | `README.md` | 🟢 47 passed in 17.80s | `63a6dd0` | `git revert 63a6dd0` |
| IT-20261217-191631 | 2026-12-17 19:16 | 演练：故意引用未登记规则 R99（未通过，自动回滚） | 演练：验证校验失败时自动回滚（证据：step5 防呆测试） | 删除 0 个新建文件 | 🔴 wf doctor 未通过：🔴 体检发现 1 项异常 | — | 已自动回滚到 `0a1b445` |
