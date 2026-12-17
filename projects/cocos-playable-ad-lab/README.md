# cocos-playable-ad-lab（G28）· Cocos Creator 3D Playable 试玩广告工程

> 求职作品：面向「Playable 试玩广告开发（Cocos Creator 3D）」岗位。真实 Cocos Creator 3.8.2 工程 + 可运行 3D/2D 试玩玩法 + 单文件 H5 打包 + 轻量化实测 + 海外广告平台适配层（Mock 容器验证）。

## 1. 这是什么

一个 20 秒「收集能量球」3D Playable 试玩广告 demo：

- **玩法**：3D 低模能量球下落，玩家左右拖动/点按收集器接球；2D UI 显示得分、倒计时、进度条与 CTA。
- **状态机**：`loading → ready（点击屏幕开始）→ playing → finished（成功/失败/超时）→ cta`。
- **三条路径**：`success`（20s 内接满 8 个球）/ `fail`（漏接 3 个）/ `timeout`（时间到），均走到 CTA。
- **打包产物**：单个 `dist/playable.html`（2.95 MB，gzip 0.62 MB，无外链资源，双击即可打开）。
- **广告平台适配**：`MetaPlayableAdapter`（`FbPlayableAd.onCTAClick`）、`AppLovinAdapter`、`MraidAdapter`、`MockAdapter`，配合 3 个本地 Mock 容器做 CTA 桥接与埋点断言。
- **埋点**：7 类事件 `ad_loaded / ad_start / tap / progress(25/50/75/100) / ad_complete / cta_click / ad_error`，单次事件去重。

## 2. 3 分钟跑起来

```powershell
# 1) 环境：Node >= 22、本机 Edge（验收用）、Cocos Creator 3.8.2
#    默认路径 C:\Users\25399\AppData\Local\Temp\cocos_setup\app\CocosCreator.exe
#    或用环境变量指定： $env:COCOS_CREATOR = "D:\...\CocosCreator.exe"

cd "D:\lg\project\工作流测试\projects\cocos-playable-ad-lab"

npm run build      # 调 Cocos Creator CLI 构建 web-mobile（release）
npm run pack       # 把构建产物内联成单文件 dist/playable.html（含文本不 base64 优化）
npm run verify     # 一键验收：静态检查 + 逻辑自测 + 3 Mock 容器 + 4xCPU 性能 + 3 张截图
npm run verify:logic   # 仅跑纯逻辑自测（3 条路径 17 条断言）
```

直接体验：浏览器打开 `dist/playable.html`（或 `dist/playable.html?ad=meta&auto=success&fast=4` 自动演示）。
本地 Mock 容器调试：用任意静态服务器把 `dist/playable.html` 与 `tools/mock/*.html` 放同一 origin 下访问 `tools/mock/meta.html`（`verify.mjs` 已内置只服务这两类文件的本地 HTTP 服务器）。

## 3. 目录结构

```
assets/scenes/Main.scene            # 3D 场景（Main Camera + GameRoot/GameController）
assets/scripts/core/
  GameController.ts                 # 状态机 / 输入 / 程序化 3D 世界 / Canvas UI / 自测入口
  gameLogic.ts                      # 纯逻辑模拟（不依赖 cc，可在 Node 直接跑）
  AdBridge.ts                       # 平台适配统一接口 + 桥接日志
  EventTracker.ts                   # 7 类埋点 + 去重 + progress 四档合并
  ResLoader.ts                      # 预加载 + 进度回调
assets/scripts/ads/                 # Meta / AppLovin / MRAID / Mock 四个适配器
assets/scripts/anim/BoneParticles.ts # 3 段骨架节点链 + 粒子驱动（代码驱动，非美术 K 帧）
assets/scripts/perf/Stats.ts        # FPS / p95 帧耗时 / 堆增长 / 首屏可交互时间采样
settings/v2/packages/engine.json    # 引擎模块裁剪（剔除 physics/spine 等重型模块）
tools/build_cocos.mjs               # Cocos Creator CLI 构建
tools/build_playable.mjs            # 单文件内联打包（dist/playable.html + manifest）
tools/runtime_shim.js               # 单文件运行时垫片（fetch/XHR/脚本拦截、DPR 限制）
tools/verify.mjs                    # 一键验收（CDP 驱动 headless Edge）
tools/verify_logic.mjs              # 纯逻辑 17 条断言
tools/mock/{meta,applovin,mraid}.html  # 3 个平台 Mock 容器
dist/playable.html                  # 单文件产物（2.95 MB / gzip 0.62 MB）
dist/build-report.json              # 基线 vs 优化后包体对比
evidence/verify_report.json         # 一键验收报告（24/24 PASS）
evidence/perf-baseline.json / perf-optimized.json
evidence/01_ready.png / 02_playing.png / 03_cta.png
docs/性能对比报告.md / 埋点清单.md / H5兼容矩阵.md
```

## 4. 优化前后对比（同机同浏览器同脚本实测）

| 指标 | 优化前（基线） | 优化后 | 变化 |
|---|---|---|---|
| 单文件 HTML | 9.20 MB | **2.95 MB** | **-67.9%**（目标 ≤5MB） |
| gzip | 2.62 MB | **0.62 MB** | **-76.3%**（目标 ≤2MB） |
| 4x CPU 节流平均 FPS | 27.6 | **59.5** | **+115%**（目标 ≥30） |
| p95 帧耗时 | 44.1 ms | **20.0 ms** | -54.6% |
| 堆增长（约 20s） | —（GC 波动） | **+4.3%**（32.14→33.53 MB） | 目标 ≤20% |
| 首屏可交互 | — | **2.4 ms**（无降速基准，加载完成即 ready） | 目标 ≤3s |

优化手段（全部有代码可指）：

1. **引擎模块裁剪**：`settings/v2/packages/engine.json` 的 `includeModules` 仅保留 `base / gfx-webgl / gfx-webgl2 / 2d / 3d / ui / particle / primitive / profiler / tween / intersection-2d / animation`，剔除 `physics-ammo(bullet wasm+asm) / spine / dragon-bones / terrain / tiled-map / video / webview / websocket / audio` 等重型模块。
2. **内联不膨胀**：`tools/build_playable.mjs` 文本类资源以原文字符串内嵌（不再 base64，省 25%），二进制才 base64。
3. **运行时 DPR 限制 1x**：`tools/runtime_shim.js` 把 `devicePixelRatio` 上限压到 1（避免高分屏 4 倍像素填充拖垮低端机帧率）。
4. **UI 渲染缓存**：`GameController.renderUI()` 对得分/倒计时文本与进度条按变化更新，不再每帧重设 Label / 重绘 Graphics。
5. **逻辑无 `new` 热路径**：`gameLogic.ts` 纯数据模拟；球节点按存活 id 复用、消失即销毁。

> 测试环境：Windows 10/11，Node v22.23.2，Microsoft Edge headless（Chromium，SwiftShader 软件渲染 `--disable-gpu`），视口 390×844，CDP `Emulation.setCPUThrottlingRate=4`；采集日期 2026-12-16。数字来源 `evidence/verify_report.json`、`evidence/perf-baseline.json`、`evidence/perf-optimized.json`、`dist/build-report.json`。

## 5. 验收结果（`npm run verify`）

`evidence/verify_report.json`：**24/24 PASS**，摘要：

- V1 页面内逻辑自测 `selftest=all`：success / fail / timeout 三路径全部 `finished`（score 8 / missed 3 / score 6）。
- V2 自动模式真实运行时打通关并触发 CTA（state=cta，事件序列完整）。
- V4 单文件 ≤5MB（2.95MB）、gzip ≤2MB（0.62MB）、无外链 script/link/img、无 three.js 冒充（内嵌 Cocos 构建产物 `__EMBEDDED_FILES__`）。
- V5 meta / applovin / mraid 三个 Mock 容器：各 `ctaCalls=1`、7 类事件齐全且单次事件不重复（progress×4）、`initErrors=[]`、`state=cta`。
- V6 4xCPU 降速 `avgFps=59.5`、结束时 59.7、堆增长 +4.3%。
- V7 三张截图：`evidence/01_ready.png`、`02_playing.png`、`03_cta.png`。
- 单文件无外部资源请求（除 favicon，本地服务器直接 204）。

## 6. 诚实边界（请勿越过）

- **广告 SDK 为 Mock 适配层**：按 Meta / AppLovin / MRAID 公开接口约定实现，并用本地 Mock 容器验证；**没有在 Meta / AppLovin 真实投放后台投放过**，不写「真实投放数据」。
- **H5 验证是桌面浏览器 headless Edge 的移动视口仿真（390×844）**，**未做 iOS / Android 真机测试**，不写「真机已验证」。
- **没有 Unity3D 客户端工作经验、没有 Blender 实操**；3D 球体/收集器为程序化几何体与 builtin-unlit 材质，不使用版权素材。
- 软著/骨架/粒子动画为 TS 代码驱动（`BoneParticles.ts`），非美术 K 帧骨骼动画资产。
- 最低引擎版本锁定 **Cocos Creator 3.8.2**（`settings/v2/packages/engine.json` 与构建日志可查）。

## 7. 面试三问

1. **Playable 为什么要单独做轻量化？怎么验证？**
   答：投放渠道对包体/加载时长有硬门槛，低端机掉帧直接影响完玩率。做法是同机同浏览器同脚本跑前后两版：包体 9.20→2.95MB（gzip 2.62→0.62MB，剔除 bullet/spine 等未用引擎模块 + 文本不 base64），4x CPU 节流 FPS 27.6→59.5（DPR 限 1x + UI 渲染缓存），堆增长 +4.3%；数字都在 `dist/build-report.json` 与 `evidence/perf-*.json`。
2. **Cocos Creator 3D 里骨骼/粒子动画怎么驱动？**
   答：`BoneParticles.ts` 用 3 段节点链（底座→臂→手）按帧改旋转/缩放，粒子用代码驱动的粒子节点池（尝试 `ParticleSystem` 组件并做兜底），不是美术 K 帧，因此节奏可与状态机联动；`GameController.ts` 里所有 3D 节点/UI 都是脚本创建（场景只有相机 + GameRoot）。
3. **你接过 Meta / AppLovin 的广告 SDK 吗？**
   答：没有真实投放后台经验，但按公开接口写了 `AdBridge` 统一接口 + `MetaPlayableAdapter`（`FbPlayableAd.onCTAClick`）/ `AppLovinAdapter`（`AppLovin.openStore`）/ `MraidAdapter`（`mraid.open`）/ `MockAdapter`，并用 3 个本地 Mock 容器验证「CTA 调用对应平台方法 + 7 类埋点单次不重复 + 无初始化错误」。真实平台差异主要在容器生命周期与字段名，适配层已隔离。

## 8. 已知限制

- Cocos Creator CLI 构建依赖本机已安装的 3.8.2 编辑器路径（`COCOS_CREATOR` 可覆盖）；引擎裁剪后的增量构建约 20–60s，改 `engine.json` 后首次重编引擎约 2 分钟。
- 单文件运行时垫片（`runtime_shim.js`）拦截 fetch/XHR/script 加载；构建产物中未被裁剪的 `meshopt` 小模块仍会被引擎动态预加载（21KB，已内嵌）。
- 验证脚本使用 headless Edge + CDP；截图分辨率为 390×844@2x，运行时画布按 1x 渲染。