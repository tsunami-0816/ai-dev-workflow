# 项目队列

> step00 一次会从若干份 JD 设计出多个候选项目；生产线按工位制推进（默认期 1 串行 1 → 期 2 双工位 → 期 3 三工位），规则见下方「产能规则」。
> 所有选中的项目先入这个队列，由 `scripts/slots.py` 按「能解锁 JD 数」自动排工位，每步用 `scripts/run_log.py` 留痕。
> **状态机**：待开工 → 进行中 → 已完成；或 → 已搁置（业务方向作废/硬件跑不动）。
> **候选池 ≠ 待开工**：backlog 里标「候选」的项目（如 #115 研发效能度量看板）只登记想法，**不在本队列总表、不占生产线**；必须先过 step00 选题闸门（JD 对账 / 撞车检查 / 硬件约束 / 工作量 ≤15 人天砍到 MVP）拍板，设计书入 `projects/_队列/` 后状态才标「待开工」。

## 产能规则（2026-11-22 拍板·期 1 起生效：双工位 → 三工位）

> 2026-11-15 的「串行=1」是为了防上下文爆掉；2026-11-22 用户授权改为并行，但**分三期上**：期 1 只看不动（仍串行 1）→ 期 2 双工位（1 运行 + 1 生成）→ 期 3 三工位（1 运行 + 2 生成）。并行不是"同时想 3 个项目"，是"每轮只推进 1 个项目、一天内多个工位各进一步"。

- **工位分工**：起服务、占端口、跑浏览器、要人工走查的只进运行槽（同一时刻 1 套）；写文档、写代码、跑单测的进生成槽。**当前生效档位写在 `_生产运行日志.md` 最新一行的「档位」列**。
- **升级条件**：期 2 需期 1 达标（看板排序正确、每日卡点 ≤3 条）；期 3 需期 2 达标（单项目 ≤2 天、门禁首轮通过率 ≥70%）。
- **回退红线**：单项目耗时 >2.5 天，或门禁首轮通过率 <60% → 立刻降一档，并在运行日志写明原因。
- **上下文隔离（硬规则）**：每轮切到某工位，只读该项目的 `_项目状态.md` + 最近 1 个产物；禁止把多个项目的代码/报错/文档同时装进上下文。
- **卡点批处理**：所有人工卡点汇总到 `projects/_生产并行看板.md`「待你 1 分钟」，一次答完；答完前其他工位照常推进。
- **看板不许停在旧快照（硬规则）**：`projects/_生产并行看板.md` 由 `scripts/slots.py` 只读生成，只在有人主动跑时才刷新。**任一项目收口、队列状态变化（进行中→已完成/已搁置）后，必须跑一次 `wf queue --sync`**——它回写队列并自动重建看板；`wf queue --check` 会比对看板计数与工位项目，发现旧快照直接报红（2026-11-25 修复：rn 项目走完第 8→11 步后看板仍写「第 8 步 · 全量测试」，根因就是没人重跑 slots）。
- **完成即接**：任一工位空出，立刻从待开工里按「能解锁 JD 数」补位（`scripts/slots.py` 自动排）。**2026-12-18 #8 起为自动执行**：自动开工会话轮里跑 `scripts/autodrive.py --apply`，生成槽空出即自动 `wf init` 下一待开工项目；碰人工卡点 / 阻塞 / 缺设计书即停；「启动队列下一个」退为手动兜底。本地机器不强行加并行，扩槽只按本页「升级条件」升档（当前 tier=2）。
- **每步留痕（硬规则）**：每推进一步，用 `py -3.11 scripts/run_log.py add` 往 `projects/_生产运行日志.md` 追加一行（时间/档位/工位/项目/步骤/产物/闸门退出码/耗时/异常）；看板每次运行用 `slots.py --archive` 归档到 `projects/_看板归档/<日期>.md`。**没有日志行的推进，视为没发生。**
- **单项目预算 ≤15 人天**：并行提吞吐，不放开范围；超预算仍拆能力簇。
- **卡 24h 必上报**：任一工位「当前卡点」非「无」超过 1 天，当天日巡检列为阻塞项。
- **搁置要有判定理由**：已搁置项目必须在「当前卡点」写明"与哪个已交付项目重复 / 零增量在哪"，否则不许挂搁置（防"假在产"）。

### 工位规则与留痕命令速查

| 命令 | 作用 |
|---|---|
| `wf queue --sync` | 回写队列事实列 **并自动重建生产并行看板**（项目收口后必跑） |
| `wf queue --check` | 校验队列 + 校验看板是否旧快照（CI / 收口后复检） |
| `py -3.11 scripts/slots.py --archive` | 重排工位 + 归档当日看板 |
| `py -3.11 scripts/run_log.py add --slot B --project <名> --step 1 --product <路径> --gate "step_gate_check --step 1" --exit 0 --minutes 25` | 追加一条运行记录 |
| `py -3.11 scripts/run_log.py kpi` | 算日产出 / 单项目耗时 / 门禁首轮通过率 / 每日卡点数 |
| `py -3.11 scripts/run_log.py tail -n 20` | 看最近 20 条执行历史 |
## 队列总表

> 🤖 **事实列**：`状态` / `完成日期` / `当前卡点` 由 `wf queue --sync` 从各项目 `_项目状态.md` + 门禁脚本自动推导生成，**禁止手改**（手改会被 `wf queue --check` 报红）。计划列（项目名 / 业务一句话 / 设计书路径 / 来源 JD / 启动日期 / 排序）仍由人维护。
> **路线取值**：`生产`（step00–11，从 0 到 1）/ `翻新`（F0–F4，既有项目逆向补证据）/ `迭代`（I0–I3，已闭环项目加增量能力）。三条路线是**同一条队列里的平等任务**，共用同一组槽（不分车道，见 §5.8 与规则 7）。

| 项目名 | 路线 | 业务一句话 | 设计书路径 | 状态 | 来源 JD | 启动日期 | 完成日期 | 当前卡点 |
|---|---|---|---|---|---|---|---|---|
| multi-tenant-crm-ticket | 迭代 | 多租户客户工单 SaaS（Java 后端 + 测试开发双栖） | `projects/multi-tenant-crm-ticket/_迭代立项.md` | 待开工 | 项目体检:2026-12-27 · T-01 P1 | - | - | 无 |
| smart-outbound-platform | 生产 | FreeSWITCH+LLM AI 外呼机器人，可视化对话流程画布 | `projects/smart-outbound-platform/00_原始项目描述.md` | 已完成 | JD4/JD5/JD6/JD13 | 2026-10-27 | 2026-10-27 | 无（门禁全绿） |
| 生产异常答疑AI助手 | 生产 | 企业生产异常 RAG 问答 | `projects/生产异常答疑AI助手/00_原始项目描述.md` | 已豁免 | 2026-10-19 | 2026-10-19 | 2026-10-20 | 2026-10-19 完成，早于 2026-10-27 门禁脚本上线日。补造 6.5/8.5/台账等产物属于补造证据，不做。 |
| saas-workflow-agent | 生产 | SaaS 自动化工作流编排（v1 企业级完整版，挑战版） | `projects/_队列/saas-workflow-agent/00_项目设计书.md` | 已完成 | JD1/JD3/JD11/JD12/JD15/JD20/JD29 | 2026-10-28 | 2026-11-01 | 无（门禁全绿） |
| llm-eval-observability | 生产 | LLM 应用评测与可观测平台（v1 企业级完整版，挑战版） | `projects/_队列/llm-eval-observability/00_项目设计书.md` | 已完成 | JD5/JD11/JD18/JD20/JD21 | 2026-10-30 | 2026-10-30 | 无（门禁全绿） |
| enterprise-rag-agent | 生产 | 企业知识库RAG问答Agent（文档上传→向量检索→带引用回答） | `projects/_队列/enterprise-rag-agent/00_项目设计书.md` | 已搁置 | 设计模块产出 | 2026-10-27 | - | 与本地已有 `D:\lg\project\enterprise-rag-java`（Spring Boot+LangChain4j+Qdrant+DashScope 企业级完整版，已在简历）重复；队列版为 Java+Python 双栈阉割 MVP，无简历增量（2026-10-31 搁置） |
| light-workflow-studio | 生产 | 轻量流程画布（v2 保底版，3种节点线性执行） | `projects/_队列/light-workflow-studio/00_项目设计书.md` | 已搁置 | v1 返厂重做 | 2026-10-28 | - | v1 saas-workflow-agent 已于 2026-10-28 闭环交付（11步全绿/用户验收）；v2 后端为 v1 阉割版，唯一增量是 AntV X6 拖拽画布（v1 为表单式 DSL 配置），增量不足以再做一个项目（2026-10-31 搁置） |
| llm-trace-dashboard | 生产 | LLM 调用追踪看板（v2 保底版，手动录入+ECharts） | `projects/_队列/llm-trace-dashboard/00_项目设计书.md` | 已搁置 | v1 返厂重做 | 2026-10-28 | - | 与 v1 llm-eval-observability 重复：v1 已于 2026-10-30 闭环交付（含 ECharts 看板/trace 列表/metrics，已推 GitHub public）；v2 砍成手动录入+SQLite，零增量（2026-10-31 搁置） |
| shopmate-ai | 生产 | ShopMate 电商AI客服运营工作台（LangGraph+RAG+文案生成+反馈闭环） | `projects/_队列/shopmate-ai/00_项目设计书.md` | 已完成 | AI运营含界面设计JD | 2026-11-04 | 2026-11-05 | 无（门禁全绿） |
| nestjs-agent-workbench | 生产 | Node.js NestJS AI对话工作台（补Node.js缺口，WebSocket流式+JWT/RBAC） | `projects/_队列/nestjs-agent-workbench/00_项目设计书.md` | 已完成 | 垦驱智能Agent岗（求职侧设计台） | 2026-11-08 | 2026-11-08 | 无（门禁全绿） |
| SparrowScheduler | 迭代 | 分布式任务调度平台（翻新线·野生入口）；迭代线 v2：分布式锁 token/释放/看门狗修复（体检 P1） | `projects/SparrowScheduler/_迭代立项.md` | 待开工 | 项目体检:2026-12-27 · T-01 P1 | - | - | 无 |
| cpp-game-server-kit | 迭代 | 现代 C++ 游戏服务器基础设施套件（epoll Reactor + 无锁日志 + Protobuf 网关 + KCP 帧同步战斗服） | `projects/cpp-game-server-kit/_迭代立项.md` | 待开工 | 项目体检:2026-12-27 · T-01 P1 | - | - | 无 |
| react-taro-microfrontend | 生产 | React 18+Taro4 跨端H5/小程序 + qiankun 微前端挂载Vue3子应用 | `projects/_队列/react-taro-microfrontend/00_项目设计书.md` | 已搁置 | 求职侧设计台：连帆/九凌/高帆/伯遇/垦驱 | 2026-11-11 | - | 见看板搁置说明 |
| tauri-rust-ai-task-desktop | 生产 | Tauri 2 + Rust 桌面 AI 任务工作台（ownership/Tokio异步/thiserror错误处理/rusqlite建模/AI任务状态机与异常恢复） | `projects/_队列/tauri-rust-ai-task-desktop/00_项目设计书.md` | 待开工 | 求职侧设计台：镜跃网络桌面开发(Tauri/Rust) | - | - | 无 |
| pytorch-inference-service | 生产 | PyTorch微调BERT中文文本分类 + ONNX导出 + FastAPI推理服务 | `projects/_队列/pytorch-inference-service/00_项目设计书.md` | 已搁置 | 求职侧设计台：宇佐智能/绍兴猫草 | - | - | 2026-12-18 清理：旧标准设计书（3.8KB，缺 must-have 覆盖/撞车检查/闸门记录），来源岗位（宇佐智能/绍兴猫草）已非当前主线；重启需重跑 step00 |
| web3-dapp-voting | 生产 | Solidity ERC20+投票合约 + Hardhat本地链 + React+MetaMask DApp | `projects/_队列/web3-dapp-voting/00_项目设计书.md` | 已搁置 | 求职侧设计台：坤汇高新Web3 | - | - | 2026-12-18 清理：旧标准设计书（3.3KB，缺 must-have 覆盖/撞车检查/闸门记录），来源岗位（坤汇高新 Web3）已非当前主线；重启需重跑 step00 |
| sd-image-workflow | 生产 | Stable Diffusion WebUI+ComfyUI+ControlNet 批量电商图生成工作流 | `projects/_队列/sd-image-workflow/00_项目设计书.md` | 已搁置 | 求职侧设计台：思元环保/丰度科技 | - | - | 2026-12-18 清理：旧标准设计书（3.4KB，缺 must-have 覆盖/撞车检查/闸门记录），来源岗位（思元环保/丰度科技）已非当前主线，且 4GB 显存跑 SD+ControlNet 环境风险高；重启需重跑 step00 |
| game-npc-dialog-agent | 生产 | 游戏智能 NPC 对话 Agent（LangGraph 多轮人设记忆 + Qdrant 游戏知识库 RAG + function calling 道具/技能/任务查询 + 对话质量回归评测） | `projects/_队列/game-npc-dialog-agent/00_项目设计书.md` | 待开工 | 求职侧设计台：网龙网络 AI研究员-游戏（技术类加分缺口，优先级排在 must_have 硬缺口之后） | - | - | 无 |
| dev-metrics-dashboard | 生产 | 研发效能度量看板（工作流自用：解析项目产物→SQLite 聚合→FastAPI+ECharts 看板；简历材料附带，按诚实边界写） | `projects/_队列/dev-metrics-dashboard/00_项目设计书.md` | 已完成 | 无来源 JD（改进建议 #115，2026-11-11 卡点1 拍板：自用工具立项） | 2026-11-11 | 2026-11-12 | 无（门禁全绿） |
| uniapp-miniapp-release-loop | 生产 | uni-app（Vue3+TS）一套代码出 H5 + 微信小程序，真机体验版→提审→发布→回滚闭环（Spring Boot + MySQL/Redis/RabbitMQ 后端，Node.js 云函数代理） | `projects/_队列/uniapp-miniapp-release-loop/00_项目设计书.md` | 已完成 | 求职侧设计台：G9（伯遇/星光兔/灰豚/高帆/云联慧算/雄伟） | 2026-11-18 | 2026-11-26 | 无（门禁全绿） |
| rn-mobile-app-release | 生产 | React Native（Expo+TS）训练打卡双端 App + NestJS/PostgreSQL/Prisma/JWT+RBAC + Jest + EAS 打包升级 + Flutter 两屏对照 | `projects/_队列/rn-mobile-app-release/00_项目设计书.md` | 已完成 | 求职侧设计台：G8（逐爱/九凌/比特鹰/连帆） | 2026-11-23 | 2026-11-25 | 无（门禁全绿） |
| ecom-scrape-rpa-dashboard | 生产 | 电商多平台采集（京东/天猫/拼多多/抖音）+ 反爬策略（限速/UA池/Cookie池/代理/退避/断点续采）+ YAML RPA 流程 DSL + pandas 清洗校验 + MySQL 窗口函数 SQL + openpyxl Excel 日报（公式/透视/图表）+ Vue3/ECharts 报表/BI 看板 | `projects/_队列/ecom-scrape-rpa-dashboard/00_项目设计书.md` | 进行中（第 10.5 步 · GitHub 推送（卡在人工/网络）） | 求职侧设计台：G1（乐福思杰士邦 电商爬虫工程师 / 索骥数据 加分项） | - | - | **10.5 GitHub 推送 · 网络阻塞（2026-12-28 夜间05）**：本地已 commit（`28a9c |
| gis-map-service-platform | 生产 | GIS 地图服务与空间分析平台：PostGIS 入库 + 坐标系/投影转换 + 数据质检 + GeoServer 发布 WMS/WFS/WCS + 空间分析（缓冲/叠加/KNN/距离）+ OpenLayers 二维（图层/标绘/查询/量算）+ Cesium 三维轨迹 + GDAL 转换裁切 | `projects/_队列/gis-map-service-platform/00_项目设计书.md` | 待开工 | 求职侧设计台：G13（湖南爵纪网络科技 GIS工程师） | - | - | 无 |
| dw-etl-pipeline | 生产 | 数据仓库 ETL 与指标治理平台：MySQL ODS/DWD/DWS/ADS 四层 + 星型模型/SCD2 + 5 个存储过程（游标/异常/事务/幂等）+ PySpark 90 天重算与对账 + 指标字典/血缘/5 类质量规则 + 3 条慢查询优化 | `projects/_队列/dw-etl-pipeline/00_项目设计书.md` | 已完成 | 求职侧设计台：G14（杭州黉门科技 数据开发工程师） | - | 2026-11-24 | 无（门禁全绿） |
| netops-security-lab | 生产 | 网络与云产品配置运维 + 等保测评实操实验室：netns+OVS 三 VLAN/路由/ACL/DHCP/DNS（Cisco/H3C 命令对照）+ Ubuntu/Windows 装机 + Nmap/OpenVAS/lynis/OpenSCAP 扫描与基线 + 等保 2.0 五份材料 + MkDocs 四本手册资料站 + 四类故障演练 | `projects/_队列/netops-security-lab/00_项目设计书.md` | 已完成 | 求职侧设计台：G16（紫光云数 资料文档工程师 / 杭州砚云仓 计算机网络助理） | - | 2026-12-26 | 无（门禁全绿） |
| miniapp-iot-device-bridge | 生产 | 设备素材小程序：微信原生 6 页面 3 组件 + Mosquitto/paho-mqtt 模拟设备（配网/心跳/参数 ACK 幂等）+ canvas 裁切预览与动画 + 设备固件 OTA 分片续传回滚 + Java 四组接口（设备/指令/素材/OTA） | `projects/_队列/miniapp-iot-device-bridge/00_项目设计书.md` | 进行中（第 8.5 步 · 安全扫描（已扫完，安全闸 fail，卡在用户拍板 Q-026）） | 求职侧设计台：G15（杭州铮锐泓川 资深前端校招 / 杭州佳其网络 java全栈） | - | - | 🔴 **第 8.5 步安全闸 fail：P1 = 1（Q-026 open，后端运行时依赖高危 CVE）→ 需用户拍板（ |
| pg-agent-data-service | 生产 | PostgreSQL Agent 数据服务：JSONB + `jsonb_path_ops` GIN + 月度分区 + tsvector/trgm 双检索对照 + 窗口函数/CTE 7 指标与 pandas 对账 + 3 条慢查询 EXPLAIN 优化 + 15 条 MySQL 方言对照 + FastAPI 5 接口 / Spring Boot JPA 最小接入 | `projects/_队列/pg-agent-data-service/00_项目设计书.md` | 待开工 | 求职侧设计台：G17（杭州睿索思人工智能 Agent开发工程师（前后端）） | - | - | 无 |
| dubbo-rpc-governance | 生产 | Dubbo 3 RPC 服务治理：Nacos 注册中心 + 订单/库存双服务 + 四种负载均衡策略分布验证 + 超时重试与 requestId 幂等 + 熔断降级与半开探测 + OpenFeign 同接口对照 + JMeter 三场景压测 | `projects/_队列/dubbo-rpc-governance/00_项目设计书.md` | 待开工 | 求职侧设计台：G19（宁波甑远商贸 java，Dubbo 加分缺口） | - | - | 无 |
| db-access-middleware-sharding | 生产 | 数据库访问中间件内核：ShardingSphere-JDBC 4 分片路由 + 读写分离/影子库 + DMS 风格 SQL 入口（白名单/RBAC/审计/限流）+ Oracle→MySQL 方言适配层 + Kafka/TDP 数据管道（幂等/背压/死信/重放）+ 慢 SQL 与连接池观测 | `projects/_队列/db-access-middleware-sharding/00_项目设计书.md` | 已完成 | 求职侧设计台：G20（杭州图尔兹信息技术 Java工程师（26届毕业生）） | - | 2026-12-28 | 无（门禁全绿） |
| rtdw-ops-support-lab | 生产 | 实时数仓 + 平台排障 + 技术支持交付：Kafka 3 分区 + Flink ODS/DWD/DWS 三层实时指标（watermark/去重/迟到旁路/幂等 upsert）+ Hive/Spark 单机 T+1 对账 + 六类系统层故障演练与排障卡 + 工单 SOP/3 案例卡/客户手册/培训讲义/POC 清单 | `projects/_队列/rtdw-ops-support-lab/00_项目设计书.md` | 待开工 | 求职侧设计台：G23（袋鼠云 技术支持工程师 MJ001273） | - | - | 无（2026-11-24 设计完成，must 7/7、总覆盖 23/23、闸门 exit 0；面试前最低交付见设计书 §2） |
| hw-bench-llm-infer | 生产 | 单机设备性能压测 + LLM 推理性能评测平台：psutil/nvidia-smi 1Hz 采样 + CPU/内存/磁盘/网卡/GPU 五场景 + Qwen2.5-0.5B 双后端 TTFT/TPOT/并发扫描 + Markdown/图表报告 + 基线回归门禁 + pytest | `projects/_队列/hw-bench-llm-infer/00_项目设计书.md` | 待开工 | 求职侧设计台：G22（小红书 服务器与LLM测试实习生） | - | - | 2026-11-23 设计书 + 冒烟骨架已在 `_队列/hw-bench-llm-infer` 内跑过（results/smoke 有产物）；正式开工需按队列规则复制到 `projects/` 初始化 `_项目状态.md`，等用户「启动队列下一个」 |
| av-media-pipeline | 生产 | 音视频处理与转码服务：FFmpeg 双档转码/双策略抽帧/HLS 切片/ASS 字幕压制 + faster-whisper ASR 转写与分段 + edge-tts 配音混音 + OpenCV 帧预处理（缩放/9:16 裁剪/去噪/CLAHE）+ Java Spring Boot 任务编排（状态机/MQ 死信/Redis 幂等/并发上限）+ 三类对账与耗时报告 | `projects/_队列/av-media-pipeline/00_项目设计书.md` | 待开工 | 求职侧设计台：G24（北京善水言信 Java后端初级开发工程师 · 音像技术栈加分缺口） | - | - | 无（2026-11-24 设计完成，must 7/7、总覆盖 14/14、9 节齐全、闸门 exit 0；4.0 人天；开不开工等用户「启动队列下一个」） |
| django-ai-assistant-service | 生产 | Django 5 + DRF + MySQL 8 的 AI 应用助理后端：7 张表 ORM/迁移 + 会话编排（上下文裁剪 / Function Calling 白名单循环 / SSE）+ 知识库混合检索（MySQL ngram 全文 + Qdrant 加权排序 + 相关性守门）+ 任务状态机与 management command 消费者（幂等/退避）+ Admin 运营复核台 + 审计日志 + N+1/慢查询/压测优化 | `projects/_队列/django-ai-assistant-service/00_项目设计书.md` | 待开工 | 求职侧设计台：G25（郑州远达图文设计 ai应用助理开发工程师 · Django 缺口） | - | - | 无（2026-11-25 设计完成，must 4/4、总覆盖 6/8、未覆盖 0、9 节齐全、闸门 exit 0；5.0 人天；开不开工等用户「启动队列下一个」） |
| idc-routing-cutover-lab | 生产 | IDC 路由交换与割接演练台：containerlab 5 节点（PE×2 / ISP×2 / SRV）双平面拓扑 + FRR 真协议栈 OSPF（area 0+1、DR/BDR、汇总、默认路由下发）+ BGP 双出口（eBGP 两家 ISP + iBGP、local-preference 主备选路）+ 策略路由按源分流 + 五类故障演练取证（链路闪断 / 邻居 down / 环路 / 黑洞 / MTU）+《机房割接方案》8 章 12 条验证清单与回退 3 步 + 华为 VRP/H3C Comware/FRR 三列命令对照 + pytest 断言 | `projects/_队列/idc-routing-cutover-lab/00_项目设计书.md` | 待开工 | 求职侧设计台：G26（杭州优云科技 网络工程师 · OSPF/BGP 硬缺口）＋ **2026-12-27 增补：迪普科技 · 测试工程师(接受26届)（§11 N1–N3 报文分层/转发原理/网络产品测试/远程故障定位，+2.5 人天）** | - | - | 无（2026-12-07 设计完成，must 8/8、总覆盖 5/6、未覆盖 0、9 节齐全、闸门 exit 0；3.0 人天；2026-12-27 增补 §11 迪普覆盖：闸门 exit 0（must 6/6、总覆盖 9/9），合计 5.5 人天；开不开工等用户「启动队列下一个」） |
| cocos-playable-ad-lab | 生产 | Cocos Creator 3D Playable 试玩广告实验室：Cocos Creator 3.8 + TS 状态机/资源加载/AdBridge/EventTracker + 20 秒 3D/2D 能量球试玩玩法（3 条路径 + 3 段骨架节点链与粒子动画代码驱动）+ 轻量化优化（资源压缩与图集规划、内存管控与帧率调优、4x CPU FPS/堆增长实测）+ Meta/AppLovin/MRAID 适配层与 3 个 Mock 容器埋点自测 + 单文件 H5 自动打包与一键验收 | `projects/_队列/cocos-playable-ad-lab/00_项目设计书.md` | 已完成（未过门禁） | 求职侧设计台：G28（北京盛木成林科技 Playable试玩广告开发 cocos） | - | - | 历史项目，未跑完成门禁 |
| sql-dialect-migration-lab | 生产 | 关系型数据库多方言实操演练台：SQL Server 2022（T-SQL）+ Oracle 21c XE（PL/SQL）双真库查询/分页/日期/函数对照、存储过程/函数/游标、备份恢复、权限、慢查询执行计划 + 达梦 DM8 / 人大金仓 KingbaseES 试用版建库认知与方言对照 + T-SQL/PL-SQL/MySQL 方言对照表 ≥15 条 + 交付文档/培训讲义 | `projects/_队列/sql-dialect-migration-lab/00_项目设计书.md` | 待开工 | 求职侧设计台：G33（新中大科技/聚仁医疗 实施工程师 · SQL Server/Oracle 方言缺口） | 2026-12-22 | - | 无（2026-12-22 设计完成，must 5/5 与 7/7、总覆盖 10/10 与 11/11、9 节齐全、闸门 exit 0；2.8 人天；等自动开工/口令） |
| after-sales-support-delivery-lab | 生产 | 售后技术支持与现场交付演练：售后技术支持知识库 + 问题分级流转/闭环台账 + 培训材料 + 现场交付演练 + 体系与 Mock 台账（复用 #2 #8 #14 #17 #26） | `projects/_队列/after-sales-support-delivery-lab/00_项目设计书.md` | 待开工 | 求职侧设计台：G34（晶盛机电/黎行科技 技术支持岗 · 售后现场交付缺口；浙江春风动力 2026-12-22 已 S5；恒图科技 · 软件实施工程师 2026-12-27 增补 §13） | 2026-12-22 | - | 无（2026-12-22 设计完成，must 5/5、8/8、4/4，总覆盖 29/29、9 节齐全、闸门 exit 0；2.7 人天；2026-12-27 增补 §13 恒图科技 · 软件实施工程师：N1–N2，+1.2 人天 → 合计 3.9 人天，闸门 exit 0 must 8/8 总 10/10；等自动开工/口令） |
| qt-desktop-render-lab | 生产 | Qt 6 跨平台桌面 GUI + OpenGL 渲染检视台：C++17 + Qt 6 Widgets（QAbstractTableModel 列表/过滤、QDockWidget 参数面板）+ QOpenGLWidget/OpenGL 3.3 Core/GLSL 330 Shader 渲染视口 + QThread 异步加载与统计 + QTcpSocket/TCP 模型服务协议 + 需求分析说明书/概要设计/详细设计文档 | `projects/_队列/qt-desktop-render-lab/00_项目设计书.md` | 待开工 | 求职侧设计台：G30（浙江闪铸集团 软件工程师（C++）· 跨平台 GUI 编程库缺口） | 2026-12-24 | - | 无（2026-12-24 设计完成，must 5/5、总覆盖 12/12、9 节齐全、闸门 exit 0；4.5 人天；等自动开工/口令） |
| cloud-core-ops-lab | 生产 | 公有云核心服务 + 云环境运维演练台：LocalStack（AWS 语义）+ Terraform IaC（VPC/EC2/S3/RDS/CloudWatch/IAM）+ 云主机初始化与基线加固 + Prometheus/Grafana/ELK 监控告警与日志 + nginx LB 扩缩容与压测 + MySQL 备份恢复/慢查询 + Redis 巡检 + 6 类故障演练 + 月度巡检报告/重大活动保障方案/SOP | `projects/_队列/cloud-core-ops-lab/00_项目设计书.md` | 待开工 | 求职侧设计台：G31（杭州云网智瑞 驻场运维工程师 · 主流云平台核心服务缺口） | 2026-12-24 | - | 无（2026-12-24 设计完成，must 6/6、总覆盖 16/16、9 节齐全、闸门 exit 0；4.6 人天；等自动开工/口令） |
| llm-account-pool-scheduler | 生产 | AI 号池与生图/生视频模型资源调度：账号状态机（ACTIVE/COOLDOWN/EXHAUSTED/INVALID）+ 租约/令牌桶 + 换号重试链 + GPT 普号/生图/muse/生图生视频四适配器（上游 Mock）+ 看板/metrics + Docker Compose | `projects/_队列/llm-account-pool-scheduler/00_项目设计书.md` | 待开工 | 求职侧设计台：G36（杭州图吧科技有限公司 · Ai号池技术人员 · AI 号池/生图/生视频号池缺口；must 5/10） | 2026-12-27 | - | 无（2026-12-27 设计完成，must_have 10/10、9 节齐全、闸门 exit 0） |
| rpa-prompt-kb-ops | 生产 | RPA 流程自动化 + 提示词/知识库运营平台：YAML 流程 DSL + Playwright 执行器动作库（真浏览器操作本地 Mock 后台）+ 重试与人工确认卡点 + 故障闭环 + Prompt 模板版本/A-B 评测 + 知识库审核项与准确率回归 + 需求池 + 使用率看板 + Docker Compose | projects/_队列/rpa-prompt-kb-ops/00_项目设计书.md | 待开工 | 求职侧设计台：G37（科睿金信 · AI实施工程师 · RPA 流程开发缺口；must 6/7） | 2026-12-27 | - | 无（2026-12-27 设计完成，must_have 7/7、9 节齐全、闸门 exit 0；5.0 人天） |
| industrial-data-acq-console | 生产 | 工业数据采集与可视化实施台：pymodbus Modbus TCP 从站模拟 + 采集器、asyncua OPC UA Server + 订阅采集、SQLite 时序表 + 报警、Vue3 ECharts 实时画面与班报/日报、deploy.sh 工业软件部署 + 需求分析文档 + GMP CSV 模板 | `projects/_队列/industrial-data-acq-console/00_项目设计书.md` | 待开工 | 求职侧设计台：G38（凯棉科技 · 实施工程师 · 工业数据采集与部署缺口；must 4/7） | 2026-12-27 | - | 无（2026-12-27 设计完成，must_have 7/7、9 节齐全、闸门 exit 0；5.0 人天） |
| hal-tml-ate-bench | 生产 | C++ HAL/TML 测试接口层 + ATE 设备软件集成台：C++17 统一 HAL 抽象（稳定 C ABI + Python ctypes SDK，3 驱动后端 × 2 仪器 profile）+ TML 测试方法库（6 方法、.tplan 计划 DSL、Limit/guardband/retry/bin、site 并行）+ Linux 用户态驱动（tty termios/ioctl FIONREAD/epoll 帧协议 + pty 仪器模拟器 + SysfsEnumerator）+ ATE 执行器 ated + 延迟直方图/jitter/吞吐 before-after bench + 量产前系统验证（自检/soak/故障注入矩阵/上下电循环/Cpk）+ 接口文档/跨层调试手册/示例/CTest+pytest | `projects/_队列/hal-tml-ate-bench/00_项目设计书.md` | 已完成 | 求职侧设计台：G35（苏州联讯仪器·底软工程师 · HR插队 2026-12-25） | 2026-12-26 | 2026-12-28 | 无（门禁全绿） |
| distributed-recommendation-engine | 迭代 | 分布式推荐引擎（召回+排序+降级） | `projects/distributed-recommendation-engine/_迭代立项.md` | 待开工 | 项目体检:2026-12-27 · T-01~T-06（P0） | - | - | 无 |
| go-api-gateway | 迭代 | Go API 网关（路由/限流/鉴权/etcd 注册） | `projects/go-api-gateway/_迭代立项.md` | 待开工 | 项目体检:2026-12-27 · T-01/T-02（P1） | - | - | 无 |
| enterprise-rag-java | 迭代 | 企业级 RAG Java 服务（知识库问答） | `projects/enterprise-rag-java/_迭代立项.md` | 待开工 | 项目体检:2026-12-27 · T-01~T-03（P0） | - | - | 无 |
| rag-qa-automation | 迭代 | RAG 问答自动化测试（接口/权限/性能） | `projects/rag-qa-automation/_迭代立项.md` | 待开工 | 项目体检:2026-12-27 · T-01/T-02/T-04（P0） | - | - | 无 |
| AegisAudit | 迭代 | 内容审核与工单处置平台（AegisAudit） | `projects/AegisAudit/_迭代立项.md` | 待开工 | 项目体检:2026-12-27 · T-01~T-04（P0） | - | - | 无 |
| multi-agent-orchestration-eval-platform | 迭代 | 多 Agent 编排评测平台（可观测/断点续跑） | `projects/multi-agent-orchestration-eval-platform/_迭代立项.md` | 待开工 | 项目体检:2026-12-27 · T-01/T-02（P1） | - | - | 无 |
| doc-semantic-platform | 迭代 | 文档语义检索平台（ONNX 向量 + Qdrant + Mongo） | `projects/doc-semantic-platform/_迭代立项.md` | 待开工 | 项目体检:2026-12-27 · T-02（P1） | - | - | 无 |

---

## 已豁免项目（跳过门禁）

> 这些项目由于历史遗留或不可抗力，**跳过完成门禁**，状态标「已豁免」。豁免不是"项目没完成"，而是"完成时门禁还没上线，不重跑"。
> 要撤销豁免（比如某个项目后来补齐了门禁产物），移走下表行即可；要新增豁免，必须在此写下具体原因。

| 项目名 | 豁免原因 | 豁免日期 |
|---|---|---|
| 生产异常答疑AI助手 | 2026-10-19 完成，早于 2026-10-27 门禁脚本上线日。补造 6.5/8.5/台账等产物属于补造证据，不做。 | 2026-10-29 |

---

## 队列规则

1. **入队**：step00 设计书机器闸门全绿后，每个选中项目的 `00_项目设计书.md` + `00_JD对账表.md` 复制到 `projects/_队列/<项目名>/`，状态标"待开工"。此时**不复制模板骨架**，不建 02_架构设计/05_代码 等空目录。
2. **启动**：用户说「启动队列下一个」/「继续下一个项目」时，取状态=待开工 且排最前的项目，从 `projects/_队列/<名>/` 复制设计书到 `projects/<名>/00_原始项目描述.md`，复制模板骨架，初始化 `_项目状态.md`，状态改为"进行中"。
3. **完成**：step10 结束后，先跑 `workflow_completion_check.py` 全绿，状态才能改为"已完成"，填完成日期。设计书留在 `_队列/<名>/` 作为档案，不删。豁免项目（见豁免清单）跳过门禁，直接改"已豁免"。
4. **搁置/抢占**：并行项目要插队时，手上的项目**必须记录三件事**——当前步骤编号、已完成到哪、下次开工清单，才能改"已搁置"。没有三件事的搁置视为无效，禁止抢占。
5. **排序**：队列按"先入先出"，但用户可以指定优先做哪个（改顺序即可，不用严格 FIFO）。并行项目按端口前缀隔离，见 `WORKFLOW_端口分配表.md`。
6. **事实列禁止手改**：`状态` / `完成日期` / `当前卡点` 由 `wf queue --sync` 从各项目看板 + 门禁脚本推导；要改状态就改看板（或跑门禁补齐产物），再 `wf queue --sync`。手改会被 `wf queue --check` 报红。
7. **三条路线同队同槽（2026-12-27 统一队列）**：生产 / 翻新 / 迭代都在本表各占一行，不再有"队列外任务"；待开工统一按 `slots.cover` 权重排队（生产＝能解锁 JD 数；迭代＝来源带 P0→9 / P1→5 / 其他→3；翻新＝底 4）。槽空出只取队首 1 条，按路线开工（生产 `wf init`；迭代看 `projects/<名>/_迭代立项.md` → `scripts/iter_intake.py`；翻新看 `_队列/<名>/_翻新立项.md` → `scripts/refurbish_intake.py`）。**槽满就等，不会生产线和翻新/迭代线同时各开一套**。迭代待开工行 `wf queue --sync` 保持「待开工」，不按 v1 看板推成已完成。

## 目录约定

```
projects/
├── _队列/                          # 待启动项目的设计书存放处
│   ├── _说明.md
│   ├── <项目A>/
│   │   ├── 00_项目设计书.md
│   │   └── 00_JD对账表.md
│   └── <项目B>/
│       └── ...
├── _TEMPLATE_新项目/               # 模板骨架（启动时复制）
├── multi-tenant-crm-ticket/        # 已完成项目（完整骨架）
└── <已完成项目>/                    # 已完成项目（完整骨架，保留）
```
