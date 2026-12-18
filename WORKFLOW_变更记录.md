# 工作流变更记录

> 每次改 `WORKFLOW_*.md`、`scripts/*.py`、`workflow_cli/*.py` 都记一行。
> 记「改了什么 + 为什么 + 原文在哪能找回 + 怎么恢复」，方便以后排查"这条规则什么时候变成这样的"。
> 追加写，不改旧行。

| # | 时间 | 文件 | 类型 | 改了什么 | 为什么 | 原文/恢复方式 |
|---|---|---|---|---|---|---|
| 1 | 2026-11-22 21:45 | `WORKFLOW_项目队列.md` | 规则 | 产能规则段 2026-11-15「串行 1 条」→ 3 槽并行（后于 23:18 改为「工位制 + 分期 + 留痕」） | 用户要求多项目并行开工 | 旧版原文见本条 23:00 行；恢复=把产能规则段整段替换为 11-15 版 |
| 2 | 2026-11-22 21:45 | `_求职流水线入口.md` | 规则 | 第 4 条补项目规则、收工单 B0 段、口令表 | 同上 | 恢复=第 4 条换回「生产串行 1 条（不变）…」；B0 换回「① 当前项目槽…」；删口令行 |
| 3 | 2026-11-22 21:45 | `WORKFLOW_工作流主控.md` | 规则 | 唤起口令加「生产看板」 | 同上 | 删该行 |
| 4 | 2026-11-22 21:45 | 上三项**全部回退** | 回退 | 逐字退回 2026-11-15 版，`wf steps --check`+`wf queue --check` 复跑全绿 | 用户指正「先方案后落地」，规则未经批准不得生效 | 已回退完成，无残留 |
| 5 | 2026-11-22 23:00 | `workflow_cli/cli.py` | Bug 修复 | `_read_board` 的 `closed` 判定：全文子串（含「门禁全绿」「已交付」）→ 行级（只认「总体状态」/「当前阶段」行，且排除含 `/` 的模板占位行） | uniapp 在产（第 9 步）被 `wf queue --sync` 误判「已完成（未过门禁）」；dw-etl 模板占位行「未开始 / 进行中 / 卡在人工 / 已交付」同样命中 | 恢复=把那 3 行改回 `info["closed"] = any(w in text for w in (...))` |
| 6 | 2026-11-22 23:18 | `WORKFLOW_项目队列.md` | 规则 | 产能规则改为「工位制 + 分期（1→2→3）+ 升级/回退条件 + 上下文隔离 + 每步留痕」，附命令速查表；队列表头 2 行同步 | 用户授权「都由你来定、每项留痕」 | 恢复=整段替换为 2026-11-15 版（见 §「产能规则」历史） |
| 7 | 2026-11-22 23:18 | `scripts/slots.py` | 新增 | 新建：读队列 + 看板 → 工位看板；支持 `--tier`（读运行日志档位）、`--archive`（归档到 `_看板归档/`） | 并行调度需要一个可审计的"今天谁上哪个工位" | 删除文件即可，不影响既有流程 |
| 8 | 2026-11-22 23:18 | `scripts/run_log.py` | 新增 | 新建：`add` / `tail` / `kpi` / `set-tier`，日志落 `projects/_生产运行日志.md` | 用户要求每项工作留痕、以后好找问题 | 删除文件 + 保留日志 md（日志可独立阅读） |
| 9 | 2026-11-22 23:18 | `projects/_生产运行日志.md` | 新增 | 初始化表头 + 补录今日 7 条（建骨架 / 基线 / 输入卡 / 规则回退 / bug 修复 / 切档位） | 补历史，保证从今天起可追溯 | 删除即可 |
| 10 | 2026-11-22 23:18 | `D:\lg\_决策记录.md` | 新增 | 新建决策台账，登记 8 条（工位制、直接进期 2、工位上限、卡点三分、回退红线、骨架当试点、强制留痕、S1 处置） | 「都由你来定」需要留下依据与撤销路径 | 删除即可 |
| 11 | 2026-11-22 23:33 | `resume/素材与脚本/scripts/s1_waiting_audit.py` | 规则 | 删掉「砍 / 保活 / 不做」判定，改为只排优先级（score = 簇内 JD 数 ×2 + 在库天数 ÷3），输出 `_S1优先级清单.md`；`--deadline` 降级为估算提示 | 用户拍板：底薪不砍、超期不砍，估算窗口不是岗位事实 | 恢复旧版需用户重新授权；旧产物 `_S1处置清单.md` 已标作废留档 |
| 12 | 2026-11-22 23:33 | `resume/素材与脚本/scripts/window_sla.py` | 规则 | S1/S0 提示去掉「来不及 / 按规则转 S5 / 会死」，改为「只作补项目排队优先级，关不关以你报的为准」；处置段落不再出现「止损/砍」 | 同上 | 恢复=把该 3 段文案改回旧句（原文见本行描述） |
| 13 | 2026-11-22 23:33 | `_口径正本.md` §1 / `_求职流水线入口.md`「不要做的事」/ `_决策记录.md` 第 8 条 / backlog #58 | 规则 | 写入「关闭唯一入口＝用户明确说岗位关闭/不招」；第 8 条推翻原「5 砍」结论 | 同上，且需可追溯 | 从上述文件删除对应段落 |
| 14 | 2026-11-25 | `workflow_cli/cli.py` | Bug 修复 | `cmd_queue --sync` 收尾自动调 `scripts/slots.py` 重建 `projects/_生产并行看板.md`；`--check` 新增 `_board_problems`：比对看板「队列：进行中X/待开工Y/已搁置Z/已完成W」计数与队列表，并校验已收口/已搁置项目不得仍留在工位 | rn 项目从第 8 步走到第 11 步收口后，`_生产并行看板.md` 仍写「`rn-mobile-app-release`：第 8 步 · 全量测试」。根因：看板是 slots.py 的只读快照，只在有人主动跑脚本时刷新；`wf queue --sync` 只改队列不回建看板，收口流程里没有"重建看板"这一步，最终停在 17:06 的旧快照 | 恢复=删 `_board_problems` / `_regenerate_board` 两个函数与 `cmd_queue` 里对应的两处调用 |
| 15 | 2026-11-25 | `WORKFLOW_项目队列.md` | 规则 | 新增「看板不许停在旧快照（硬规则）」：任一项目收口/队列状态变化后必须跑 `wf queue --sync`（自动重建看板），`--check` 会校验快照；命令速查表补两行 | 同上，防止再出现"看板说第 8 步、实际已交付"的错口径 | 删除该规则行与速查表中对应两行 |
| 16 | 2026-11-25 | `prompts/step10_交付复盘.md`、`prompts/step11_工作流自迭代.md` | 规则 | step10 交付自检新增「收口后跑 `wf queue --sync` 并复检」；step11 ③ 由「跑 --check」改为「先 `--sync`（重建看板）再 `--check`」 | 同上，把动作绑到收口步骤上，不靠人记 | 删除 step10 自检该行；step11 ③ 恢复为单跑 `--check` |
| 17 | 2026-11-25 | `WORKFLOW_工作流主控.md`（口令表）、`WORKFLOW_执行约定.md`（三、项目锚点）、三份 `_项目状态.md` 标题 | 规则 | 并行期口令必须带项目名；Agent 回复首行固定 `【<项目> · 第 X 步】`；「人工检查通过」一次只解一个项目的卡点；看板进行中 ≥2 而口令不带项目名时必须先问不得猜；状态看板标题加项目名 | 起因：rn 与 uniapp 同一天都走「第 9 步」、同一个槽 A 接力，用户把 uniapp 的第 9 步读成「rn 已验收完又回退到第 9 步」，怀疑流程错乱 | 恢复主控三条口令原文；删执行约定「项目锚点」小节；标题去掉 `· <项目名>` |
| 18 | 2026-12-17 | `.gitignore`、`projects/cocos-playable-ad-lab/_项目状态.md`、`WORKFLOW_项目队列.md` | 基线 | 提交 2026-11-25 以来 282 个未入库文件为基线（tag `baseline-20261217`）；`.run/` 与 cocos `library/temp/local` 加入忽略；给求职侧直接交付的 cocos 补极简看板，`queue --sync` 后状态=已完成（未过门禁） | 工作区 59 改动 + 119 未跟踪，出错无法回滚；cocos 缺看板导致 `queue --check` 红且 sync 误推为进行中 | `git checkout baseline-20261217`；删 cocos `_项目状态.md` 行恢复 |
| 19 | 2026-12-17 | 根目录与 `docs/archive/` | 瘦身 | 删 `.run/`、`.pytest_cache/`、`__pycache__/`、`egg-info/`、`.screenshots/`、`step00_产出_*`、`docs/_jd_crop/`、`_shots/`、`jmeter.log`；`WORKFLOW_项目队列.md.bak-20261115` 与 `WORKFLOW_SOP_差异台账.md` 移入 `docs/archive/` 并更新 3 处引用；`WORKFLOW_改进建议.md` 90KB→6.7KB（122 条已闭环移入 `docs/archive/改进建议归档_20261217.md`，仅留 7 条未结） | 用户要求精简到极致、去掉无用物 | `git revert` 本条 commit；归档文件都在 `docs/archive/`，可随时移回 |
| 20 | 2026-12-17 | `workflow_cli/cli.py`、`README.md`、`pyproject.toml`、`WORKFLOW_SOP.md` | 新增/合并 | 新增 `wf step <步骤号>` 单步卡（输出本步 SOP 原文 + 提示词路径 + 必交产物 + 回退步骤）；`README_使用说明.md` 合并进 `README.md` 后删除，`pyproject.toml` 的 readme 改为 `README.md`；修正 README 脚本数 21→26、提示词 21→22；SOP §2.0 加提速入口一行 | 每步整份读 55KB SOP 太慢；两份 README 都是"怎么用"；README 数字与实物不符 | 删 `cmd_step`/`_sop_step_excerpt` 与 `step` 子命令；`git show 0ebfb0c:README_使用说明.md` 可取回旧文件 |
| 21 | 2026-12-17 | `workflow_cli/cli.py`、`scripts/workflow_completion_check.py`、`scripts/tests/` | 新增/修复 | 新增 `wf doctor` 一键体检（steps/queue/sop_view 三检 + git 工作区 + 失败日志审计）；`_scan_forbid` 跳过 `>` 开头的规则引用行，修复 ecom 安全报告「P1 未清零」误伤；修正两个过期测试（流程图漏步骤需删全部 10.6 出现；输入卡闸判定改为读取 gate_states 当前状态而非假设观察期） | 项目闭环/改动后缺统一体检入口；3 个测试在本次改动前已红 | 删 `cmd_doctor` 与 `doctor` 子命令；恢复 `_scan_forbid` 跳过块引用那 2 行；`git revert` 测试改动 |
| 22 | 2026-12-17 | `workflow_cli/cli.py`、`README.md`、`WORKFLOW_自动迭代日志.md`（新建） | 新增 | 新增 `wf retro`（失败日志/backlog/体检台账 → 改进提案）、`wf iterate start/finish/abort`（基线须全绿；finish 自动跑 doctor+pytest，全绿自动 commit `auto-iter:` 并写 `WORKFLOW_自动迭代日志.md`，不绿自动回滚并记日志）、`wf history`；doctor 增 `--allow-dirty` | 用户要求工作流自动迭代学习、但每次改动必须人类可读可查可回滚 | 删 `cmd_retro`/`cmd_iterate`/`cmd_history` 及对应子命令；删除 `WORKFLOW_自动迭代日志.md`；历史自动迭代改动均以 `auto-iter:` 提交，可逐条 `git revert` |
| 23 | 2026-12-17 | `workflow_cli/cli.py`、`README.md`、`docs/自动迭代/`（新建） | 新增 | 自动进化闭环（方案 A）：`wf reflect` 扫 `_失败日志.md` 新增行自动生成反思卡 `docs/自动迭代/提案_RF-*.md` + `待反思.md`（首次只建 111 条基线）；`wf log` 成功、`wf queue --sync` 检测到新闭环时自动触发（闭环自动写 `retro_*.md`），`wf doctor` 红灯打印反思提示；`wf iterate finish` 增 L3 拦截（改 SOP/卡点/底线规则文件需 `--l3-ok` 人工确认）、24h 同句去重、按 evidence 里的 RF 编号回写待反思状态；`wf digest` 生成日报 `docs/自动迭代/日报_YYYYMMDD.md` | 用户要求"边工作边反思边自我升级"，同时要能看懂可回滚 | 删 `cmd_reflect`/`cmd_digest`/`cmd_digest` 及队列/日志钩子、L3_PATHS/REFLECT_HINT 常量与检查；删除 `docs/自动迭代/`；`git revert` 逐条回滚 |

| 24 | 2026-12-18 | `WORKFLOW_SOP.md`、`workflow/steps.yaml`、`workflow_cli/cli.py`、`scripts/run_log.py`、`scripts/slots.py`、`README.md`、`WORKFLOW_工作流主控.md`、`WORKFLOW_卡点协议.md`、`WORKFLOW_规则库.md`、`WORKFLOW_项目队列.md`、`projects/_TEMPLATE_新项目/_项目状态.md`、4 个规则载体 | 规则+工具 | 六维优化落地 v1.4：人工卡点 7→3 必停 + 默认放行表；强制换对话 7→2 硬节点；16 阶段映射（`wf stages`/`wf stage`）；`wf done` 一键收口（回写看板+推进阶段+运行日志）；`wf gate` 闸门登记（fail 自动写失败日志）；`wf pause/resume`；`wf init --route` 裁 F/I 行；doctor 增停滞感知/运行日志留痕/文档数字口径三检；slots 首屏停摆提醒；`run_log kpi` 改工时小时+自然日跨度+样本量+红线评估；队列预算 5→15 人天；README 29→31 步骤/26→27 脚本/卡点与换对话口径 | 2026-12-18 六维自查 Q1–Q21；用户确认卡点越少越好、21 项全做、停摆很久 | 回滚：`git checkout -- worktree`；删除 `cmd_stages/cmd_stage/cmd_done/cmd_gate/cmd_pause/cmd_resume` 与 steps.yaml `stages:`/`gates:` 段；卡点 7 处旧表见本条 commit 前版本 |

| 25 | 2026-12-18 | `WORKFLOW_SOP.md`、`WORKFLOW_一页流程地图.md`（新建）、`WORKFLOW_选题命中台账.md`（新建）、`scripts/hit_ledger.py`（新建）、`scripts/tests/test_main_chain_dryrun.py`（新建）、`workflow_cli/cli.py`、`README.md` | 新增+精简 | Q17 选题命中台账（13 个项目：简历/问答库自动扫描 + `hit_ledger.py log` 记投递/面试/offer）；Q18 独立评审隔离（`wf review-pack` 生成隔离输入包；`wf done --step 5.5` 校验报告声明 reviewer=新对话/sub-agent）；Q20 主链干跑测试（19 步 wf init→gate→done 到已交付 + review-pack 测试）；Q21 SOP 瘦身（§8/§9/§10 迁 `docs/archive/SOP_审计与迁移_20261209.md`，新增一页流程地图；doctor 增加命中台账/流程地图校验） | 2026-12-18 六维优化下一波（用户确认执行） | 回滚：删除新建文件与 cli 中 cmd_review_pack/_check_review_isolation 及对应 parser；SOP §8-10 原文见归档文件 |

## 规则类改动怎么自查

1. `py -3.11 workflow_cli\cli.py steps --check` → 步骤/规则/门禁产物一致
2. `py -3.11 workflow_cli\cli.py queue --check --allow-missing` → 队列事实列与看板一致
3. `py -3.11 scripts\run_log.py tail -n 5` → 最近谁动了什么
