# ai-dev-workflow

![CI](https://github.com/tsunami-0816/ai-dev-workflow/actions/workflows/ci.yml/badge.svg)
![License](https://img.shields.io/badge/license-MIT-blue)
![Python](https://img.shields.io/badge/python-3.8%2B-yellow)

> 一套驱动 AI 从 0 到 1 交付项目的标准化工作流：31 个步骤 id（设计模块 0.1–0.5 共 5 个 + 生产线 19 个 + 翻新线 F0–F4 5 个 + 迭代线 I0–I1 2 个；人按 16 阶段推进）+ CLI 工具 + 28 个脚本（校验 / 门禁 / 采集 / 工具）+ 22 份提示词模板，覆盖架构评审、接口契约、安全扫描到 P0 回归全链路。

---

## 亮点

- **31 个步骤 id**：设计模块 0.1–0.5（5 个）+ 生产线 1–11（含 5.5/6.5/7.5/8.5/10.0/10.5/10.6，19 个）+ 翻新线 F0–F4（5 个）+ 迭代线 I0–I1（2 个）；每步产物按编号落盘，步骤单一事实源在 `workflow/steps.yaml`。人按 16 个阶段推进（`wf stages`），机器按 31 子步校验；流程分 轻档 / 标准档。
- **CLI 工具 `wf`**：一行命令创建项目脚手架、查看进度看板、调取提示词模板、记录失败日志、触发机器校验。
- **28 个脚本按职责分四类**：校验 / 门禁（依赖真实性、OpenAPI 契约、密钥扫描、P0 回归、完成门禁、设计→实施映射、环境预检、UI/taste）、数据采集（失败日志、作品集画像、规则使用统计）、辅助工具（长图切分、一次性维护脚本）、流水线衔接（翻新迁入、推送前置检查）。数字以 `scripts/*.py` 实际文件数为准。
- **机器校验优先于 AI 自检**：AI 的评审/报告只是参考，脚本结果才是判据，专治幻觉依赖、臆造接口、跳过验证。
- **自动迭代且可查可回滚**：`wf retro` 从失败日志与未结 backlog 生成改进提案；`wf iterate start/finish` 自动跑 `wf doctor` + `pytest`，全绿才自动提交（`auto-iter:` 前缀）并把「改了什么/为什么/证据/commit/回滚命令」写入 `WORKFLOW_自动迭代日志.md`，不绿自动回滚；`wf history` 随时查每次改动。
- **真实示例项目已全流程交付**：基于本工作流完成「生产异常答疑 AI 助手」（FastAPI + Chroma + 混合检索 + 三级兜底），47 项 e2e 断言全通过，P0/P1 Bug 清零。

---

## 架构

### 生产线主流程（step 1–11，下图省略部分机器闸门；完整清单见 `WORKFLOW_SOP.md` §2 与 `workflow/steps.yaml`）

```
1 项目基线定义
  ↓
2 技术架构设计
  ↓
3 架构评审（自动闸，≤3 轮，不通过回 2）
  ↓
4 任务拆解与开发规范
  ↓
5A 后端开发 ──┐
              ├── 产出 OpenAPI 契约
5B 前端开发 ──┘
  ↓
5.5 独立代码 Review（机器闸门：另起 reviewer 新上下文，只审不改；高风险变更才叫人）
  ↓
6 本地冒烟 ──── 阶段一 AI 自启动探活 / 阶段二 Agent 代走主流程（默认放行）
  ↓
6.5 接口契约校验（脚本）
  ↓
7 全链路联调（不设轮次上限，按收敛判据）
  ↓
8 全量测试（不设轮次上限，按收敛判据；P0 用例存 p0_cases.json）
  ↓
8.5 安全扫描（自动闸：P0/P1=0 自动过）
  ↓
9 最终验收（自动闸：预走 + 台账清零）
  ↓
10 交付复盘 → 10.0 完成门禁（机器卡点）→ 10.5 推送 GitHub → 10.6 简历适配 → 11 工作流自迭代
```

### 技术栈

| 模块 | 技术 |
|---|---|
| CLI 工具 | Python 3.8+ / argparse |
| 依赖校验 | PyPI JSON API / npm Registry / Maven Central |
| 契约校验 | OpenAPI 3.0 规范解析 + 前端调用静态扫描 |
| 安全扫描 | 正则模式匹配（API Key / Token / 数据库连接串 / 私钥） |
| 示例项目后端 | FastAPI + SQLAlchemy + Chroma + JWT |
| 示例项目前端 | Streamlit（多页面） |

---

## 快速开始

### 安装

```bash
# 克隆仓库
git clone https://github.com/tsunami-0816/ai-dev-workflow.git
cd ai-dev-workflow

# 安装 CLI 工具（安装后全局可用 wf 命令）
pip install -e .
```

### 启动一个新项目

```bash
# 1. 从模板创建项目（自动复制目录结构 + 初始化进度看板）
wf init my-project --desc "一个基于 RAG 的智能问答系统，使用 FastAPI + Chroma"

# 2. 查看所有项目及当前阶段
wf list

# 3. 查看某个项目的进度看板
wf status my-project

# 4. 获取当前步骤应使用的提示词模板
wf next my-project

# 5. 打印指定步骤的提示词模板
wf prompt 2       # 第 2 步 技术架构设计
wf prompt 8.5     # 第 8.5 步 安全扫描
```

### 机器校验

```bash
# 依赖版本真实性校验（解析 requirements.txt / package.json / pom.xml，批量查官方源）
wf check deps ./projects/my-project/05_代码/backend

# 硬编码密钥扫描
wf check secrets ./projects/my-project/05_代码

# 导出后端 OpenAPI 契约
wf check contract export http://127.0.0.1:8000/openapi.json ./openapi.json

# 校验前端调用符合契约（0 臆造接口）
wf check contract check ./openapi.json ./projects/my-project/05_代码/frontend

# P0 自动化回归测试
wf check regression ./projects/my-project/08_测试/p0_cases.json
```

### 失败日志

```bash
wf log my-project --step 6 --category 真实运行报错 \
  --desc "启动后端时报 ModuleNotFoundError: no module named 'chromadb'" \
  --root-cause 幻觉依赖/版本
```

---

## 示例项目：生产异常答疑 AI 助手

基于本工作流全流程交付的真实项目，位于 `projects/生产异常答疑AI助手/`。

### 项目定位

面向生产环境运维场景的智能答疑系统：用户上传异常处理文档构建知识库，提问时通过 RAG 混合检索召回相关知识，大模型生成答案；未命中时自动降级为工单派单。

### 核心成果

| 维度 | 数据 |
|---|---|
| 后端代码 | 49 个 Python 文件 / 2086 行 |
| 前端代码 | 10 个 Python 文件 / 774 行，8 个页面 |
| 数据库 | 12 张表（用户 / 会话 / 消息 / 工单 / 知识库 / 文档 / 审核 / 通知 / 评估等） |
| API 接口 | 25 个路由，OpenAPI 契约导出 |
| RAG 策略 | 向量检索 + BM25 混合检索 + 分级三级兜底（知识库命中 → 大模型直答 → 自动派单） |
| 全链路联调 | 47 项 e2e 断言，第 2 轮 47/47 PASS |
| 全量测试 | P0 自动化 20/20 通过，边界测试 11 项全绿 |
| 安全扫描 | 密钥扫描 0 命中；修复 P1 路径穿越漏洞；人工渗透 8 项通过 |
| 最终验收 | 用户走查 A1-A7 全过，验收通过 |

### 文档产物链

```
projects/生产异常答疑AI助手/
├── 01_项目基线说明书.md
├── 02_架构设计/
│   ├── 第一轮技术架构设计文档.md
│   └── 第二轮技术架构设计文档.md
├── 03_评审报告/
│   ├── 第一轮架构评审报告.md
│   └── 第二轮架构复审报告.md
├── 04_任务拆解与开发规范.md
├── 05_代码/
│   ├── backend/    (FastAPI + RAG)
│   └── frontend/   (Streamlit)
├── 06.5_契约/      (openapi.json + 校验记录)
├── 06_冒烟/        (冒烟记录 + 验证脚本)
├── 07_联调/        (检查清单 + 修复说明 + e2e 脚本；问题记入 _问题台账.md)
├── 08_测试/        (用例清单 + 性能/Allure 报告 + p0_cases.json；Bug 记入 _问题台账.md)
├── 08.5_安全扫描/  (安全扫描报告 + 3 个扫描脚本)
├── 09_验收/        (最终验收清单与报告)
└── 10_交付/        (交付复盘.md + 交付包与上线方案.md)
```

---

## 目录结构

```
ai-dev-workflow/
├── README.md                  ← 你正在看的
├── **WORKFLOW_SOP.md**        ← **唯一规则来源**：三条路线全流程 + 3 处必停卡点（其余默认放行）+ 自动闸 + 变更记录
├── docs/archive/WORKFLOW_SOP_差异台账.md  ← SOP 建立时的 30 条差异裁决记录（已闭环，归档追溯）
├── **SOP视图.html**           ← SOP 的可视化页面（由脚本从 SOP 现场渲染，不是第二份内容）
├── WORKFLOW_工作流主控.md       ← 入口与流程图（不含规则正文）
├── WORKFLOW_步骤定义.md         ← 机器索引：步骤 id / 名称 / 提示词
├── WORKFLOW_规则库.md           ← 机器索引：8.0 登记表（体检范围唯一口径）+ 休眠区
├── WORKFLOW_卡点协议.md         ← 机器索引：卡点 id 索引
├── WORKFLOW_执行约定.md         ← 纯指针（原内容已并入 SOP）
├── AGENTS.md                  ← 项目规则（给 AI Agent 看的行为约束）
├── pyproject.toml             ← Python 包配置（pip install -e . 后可用 wf 命令）
├── LICENSE                    ← MIT 许可证
├── .gitignore
├── prompts/                   ← 全部步骤提示词模板（含 step00.1–0.5 设计模块）
│   ├── step00_1_拆解JD.md
│   ├── step00_2_建画像库.md
│   ├── step00_3_选题设计.md
│   ├── step01_项目基线定义.md
│   ├── step02_技术架构设计.md
│   ├── step03_架构评审卡点.md
│   ├── step04_任务拆解与开发规范.md
│   ├── step05A_后端开发.md
│   ├── step05B_前端开发.md
│   ├── step05_5_代码独立review.md
│   ├── step06_本地运行与冒烟.md
│   ├── step07_全链路联调.md
│   ├── step08_全量测试.md
│   ├── step08_5_安全扫描.md
│   ├── step09_最终验收.md
│   ├── step10_交付复盘.md
│   ├── step10_简历适配.md
│   ├── step11_工作流自迭代.md
│   ├── appendixA_通用修复回归模板.md
│   ├── appendixB_上下文裁剪策略.md
│   └── input_card_templates.md
├── scripts/                   ← 28 个脚本（校验/门禁/采集/工具，含 prepush_check / autodrive / hit_ledger）+ tests/ 自检用例
│   ├── dependency_checker.py      依赖版本真实性校验
│   ├── api_contract_validator.py  OpenAPI 接口契约校验
│   ├── security_scan_secrets.py   硬编码密钥扫描
│   ├── p0_regression_test.py      P0 自动化回归测试
│   ├── log_failure.py             失败日志结构化记录
│   ├── prepush_check.py           公开推送前硬闸（.gitignore/历史密钥/大文件/可见性）
│   ├── sop_view.py                把 WORKFLOW_SOP.md 渲染成 SOP视图.html（--check 查是否落后）
│   └── README_脚本说明.md
├── workflow_cli/              ← CLI 工具源码
│   ├── __init__.py
│   └── cli.py
├── projects/
│   ├── _TEMPLATE_新项目/          ← 新项目模板（wf init 从这里复制）
│   └── 生产异常答疑AI助手/         ← 真实示例项目（主线全流程交付）
└── docs/
    └── 参考资料/
```

---

## 目录与命名口径

- `projects/<项目名>/` 是活跃 / 已交付项目；`projects/_队列/` 存已设计好、等待开工的设计书；`projects/_archive_v1/` 是早期 v1 归档（**不参与队列、无看板，仅作对照，不要当成可继续推进的项目**）；`projects/_TEMPLATE_新项目/` 是 `wf init` 复制的骨架模板。
- `prompts/` 共 22 份：19 份步骤模板 + 2 份附录（appendixA 回归模板 / appendixB 上下文裁剪）+ 1 份输入卡模板。带小数的步骤用下划线（`step05_5_`、`step08_5_`），`step10_交付复盘.md` 与 `step10_简历适配.md` 是同一阶段的两份不同模板——文件名以 `workflow/steps.yaml` 的 `prompt` 字段为唯一准绳，改名必须同步改 yaml。
- 根目录 `WORKFLOW_*.md`：现行 5 份权威（主控 + 四个专项文件）+ 运行台账（规则体检台账 / taste 观察）+ `docs/archive/` 历史档案（诊断报告、D1 方案、历史 backlog）。历史档案里的「主控 §2 / §8」指 2026-11-08 之前的旧版章节编号，勿按现行章节查找。
- 不写死本机盘符：作品集扫描根目录由脚本位置推导，JD 仓库用环境变量 `WORKFLOW_JD_REPO`，翻新源目录用命令行参数传入。

---

## 核心设计原则

1. **卡点不跳过**：人工卡点只有 3 处必停（step00 卡点1 选题拍板、G5 关键代码审批、视觉方向拍板 = G9 + 5B 精修挑版合并）；其余（第 6 步冒烟阶段二、第 11 步轻确认、翻新 R-1 / R-2、step1 三项）一律默认放行、看板留痕，用户可随时推翻；第 3 / 8.5 / 9 步与迭代 R-3 是自动闸。完整表见 `WORKFLOW_SOP.md` §5.1 / §5.1.1。
2. **机器校验优先于 AI 自检**：脚本结果才是判据，AI 的评审/报告只是参考。
3. **真实报错驱动修复**：第 6 步起所有修复基于真实终端报错，禁止凭空猜 Bug。
4. **失败必记录**：任何返工、卡点拦截、评审打回，当场记入项目 `_失败日志.md`。
5. **评审限轮、修复限收敛**：只有第 3 步架构评审限 3 轮（第 2 轮起只验上一轮 P0、不新增 P0，防 AI 评审完美主义）；Bug 修复不设轮次上限，改用收敛判据——每轮 open P0/P1 存量须单调不增（新发现的问题单列，不计回升），同一根因连续 3 次无效或存量回升则回流第 3 步。
6. **产物落盘**：每步产出写入项目对应编号目录，不靠对话记忆充当产物；`_项目状态.md` 是唯一进度看板。

---

## 使用说明

> 规则来源只有一个：[`WORKFLOW_SOP.md`](WORKFLOW_SOP.md)。本节只讲「怎么用」，不复述流程细节；冲突时以 SOP 为准。

**怎么用（三句话）**

1. **选题**：说「按 JD 选题」，产出选题矩阵（卡点1：你拍板方向）和一页纸设计书（机器闸门校验技术栈/工作量/技能点覆盖率，全绿自动入队，报红才叫你）。
2. **开工**：说「开工：<项目名>」从预备仓库启动，或「启动新项目：<项目名>，<描述>」直接开工。
3. **推进**：说「继续」；贴报错就说「这是报错：<粘贴>」；确认通过就说「人工检查通过，继续」。

**需要你亲自确认的卡点**：只有 3 处必停（step00 卡点1、G5 关键代码审批、视觉方向拍板），完整表见 `WORKFLOW_SOP.md` §5.1；其余默认放行（§5.1.1）。第 3 步架构评审、第 8.5 步安全、第 9 步验收是自动闸，不停人。

**进度与产物**：每个项目的 `_项目状态.md` 是**唯一进度看板**；每步产物落盘到对应编号目录，不靠对话记忆。跨对话说「继续」，先读看板恢复现场，不重做已完成步骤。

**强制换对话节点（2 处硬节点：5→5.5、9→10）**：到点会**停下来**，给一张交接卡和一句可直接粘贴的「继续 `<项目名>`，当前在 step X」，然后本条消息结束；其余节点改为触发式（上下文压缩过 / 跨 ≥3 大步骤 / 连续 2 轮修复无进展）。随时说「换对话」即可强制中断。

第 6~9 步发现的问题**只在项目根目录 `_问题台账.md` 记一次**（`open`→`fixed`→`verified`），不再分别建联调问题清单 / BUGLIST / 回归报告；台账里还有 open 或 fixed 的 P0/P1 时，门禁会把放行卡住。

**常用命令**

```bash
wf init <项目名> --desc "描述"      # 从模板建项目骨架
wf next <项目名>                    # 当前步骤 + 对应提示词模板
wf step <步骤号>                    # 单步卡：本步 SOP 原文 + 提示词路径 + 必交产物（如 wf step 6 / wf step 5A / wf step F0）
wf prompt <步骤号>                  # 只打印该步提示词模板全文
wf list                             # 所有项目与当前阶段
wf steps                            # 列出 steps.yaml 登记的步骤（--check 校验一致性）

# 自动迭代（自学习闭环，全部可查可回滚）
wf retro [--write]                  # 自迭代复盘：失败日志根因 + 未结 backlog → 改进提案
wf iterate start --reason "..." --evidence "..."   # 开始一次自动迭代（要求 doctor+pytest 基线全绿）
wf iterate finish --summary "..."   # 结束：全绿自动提交(auto-iter:)+写 WORKFLOW_自动迭代日志.md；不绿自动回滚
wf iterate abort                    # 放弃并回滚到迭代前
wf history                          # 查看自动迭代日志（改了什么/为什么/commit/回滚命令）
wf reflect                          # 反思入口：失败日志新增行 → 反思卡 docs/自动迭代/提案_<编号>.md（wf log 自动调用）
wf digest                           # 自动迭代日报：当天升级记录 + 待反思 → docs/自动迭代/日报_YYYYMMDD.md

# 队列事实列（状态/完成日期/当前卡点）：从看板+门禁推导，禁止手改
wf queue --sync                     # 回写队列事实列并重建生产并行看板
wf queue --check --allow-missing    # 校验队列是否与看板/门禁一致（CI 用）

# 完成门禁（改队列状态为"已完成"前必须全绿）
python scripts/workflow_completion_check.py projects/<项目名>

# 工作流自身自检（CI 也跑；含「故意破坏文档、校验器必须报红」的负向用例）
wf doctor                            # 一键体检：steps/queue/sop_view 三检 + git 工作区 + 失败日志审计
python -m pytest scripts/tests -q
```

---

## License

[MIT](./LICENSE)
