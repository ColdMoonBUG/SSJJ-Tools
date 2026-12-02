# 任务计划（plan.md）：《生死狙击》4399 微端分析与透视/自瞄工具交付

> 工作流程规范：`d:\Ccode\ssjjmeihua\agent-game.md`
> 目标与授权记录：`d:\Ccode\ssjjmeihua\agent-game\target.md`
> 工作根目录：`d:\Ccode\ssjjmeihua\agent-game\`

---

## 1. 最终交付目标

围绕用户指定的《生死狙击》（4399 / Wooduan 微端，安装路径 `C:\Program Files (x86)\Wooduan\SSJJ-4399`），按 `agent-game.md` 完整交付：
1. **引擎与版本基线**：进程关系、模块清单、SHA256、架构、Unity 版本与脚本后端识别，以及必要的脱壳/元数据/内存 Dump 验收记录。
2. **反作弊与保护机制分析报告**：组件清单、句柄状态、受阻边界与对照证据（严守第三轮红线）。
3. **核心数据结构与地址定位**：透视（ESP）与自瞄所需的实体列表、阵营、血量、世界坐标/头位、相机与 ViewProjection 矩阵、视角（Pitch/Yaw）定位路径与配置（`agent-game/configs/`）。
4. **可运行程序与完整源码**（`agent-game/src/` 与 `agent-game/output/`）：支持透视（ESP）与自瞄功能，具备明确启停控制、状态指示、异常保护与退出恢复。
5. **汇总分析与验收文档**：`agent-game/analysis.md` 与各子代理证据文档（`agent-game/evidence/`）。

---

## 2. 第三轮动态执行范围（所有子代理必须严格遵守）

- **允许执行**：在已确认授权的目标与测试环境内，开展脱壳、运行时内存 Dump、进程句柄状态与保护机制分析，以及透视、自瞄等功能的开发和验证。
- **不执行（硬性红线）**：关闭、禁用、篡改或绕过反作弊组件及其保护机制，包括 `ACE-BOOT`、`ACE-BASE`、`ACE-CORE`。涉及解除目标句柄保护以规避反作弊的操作，也归入此范围。
- **遇到边界时**：记录具体受阻操作、错误码与证据，继续推进不依赖该操作的分析和开发事项，不将局部受阻扩大为整个任务停止。

---

## 3. 可复用子代理分工（严格文件与证据隔离）

- **子代理 A（引擎与静态分析专员）**
  - 必读：`plan.md`、`agent-game/target.md`、`agent-game.md` 第 2、3、5、9 节
  - 负责：目录与模块指纹（路径/SHA256/架构/版本）、引擎与脚本后端识别、静态反编译/元数据解析与 Dump 评估。
  - 产出：`agent-game/evidence/subA_engine_static.md`、`agent-game/dumps/`（按需）
- **子代理 B（运行时与地址结构专员）**
  - 必读：`plan.md`、`agent-game/target.md`、`agent-game.md` 第 3、3.1、4、5、9 节
  - 负责：进程基线、本机分析工具核验、运行时模块基址/RVA/字段偏移/指针链定位（实体列表、阵营、血量、坐标/骨骼、相机矩阵、视角），并输出版本化地址配置。
  - 产出：`agent-game/evidence/subB_runtime_offsets.md`、`agent-game/configs/`
- **子代理 C（反作弊与保护机制分析专员）**
  - 必读：`plan.md`、`agent-game/target.md`、`agent-game.md` 第 6、8.1、9 节
  - 负责：反作弊与保护组件识别（用户态/驱动/完整性/句柄保护）、各能力（读取/覆盖层/输入）受阻边界与对照实验，记录真实错误码与证据。
  - 产出：`agent-game/evidence/subC_anticheat_analysis.md`
- **子代理 D（功能实现与集成验证专员）**
  - 必读：`plan.md`、`agent-game/target.md`、`agent-game.md` 第 7、8、8.1、9 节
  - 负责：`agent-game/src/` 工程架构、ESP 透视与自瞄模块实现、构建产物（`agent-game/output/`）与场景/退出恢复验收。
  - 产出：`agent-game/evidence/subD_impl_verify.md`、`agent-game/src/`、`agent-game/output/`

---

## 4. 阶段与进度

- [x] **阶段 0**：确认目标游戏路径与第三轮执行范围，建立 `plan.md` 与 `agent-game/target.md`
- [x] **阶段 1**：四路子代理并行完成基线识别、工具核验、反作弊边界分析与工程骨架准备
- [x] **阶段 2**：深度静态 ECS 布局导出、外部运行时探测脚本与版本化配置、外部采集/输入核心模块实现
- [x] **阶段 3**：完整编译构建（0 错误 0 警告）、`--check` 配置校验与 `--demo` 离线数学回归通过
- [x] **阶段 4**：完成 `agent-game/analysis.md` 最终交付汇总（活体对局动态偏移与四步对照实测待本机启动游戏后执行）
