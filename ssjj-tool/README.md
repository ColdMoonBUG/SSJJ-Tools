# 生死狙击工具箱（SSJJ Toolbox v2.4.1）

面向《生死狙击》（4399 / Wooduan 微端）的**企业级分层架构桌面工具箱**，采用左侧 4 大业务域分组导航栏、顶部实时健康状态栏、亮/暗双主题语义设计系统与统一模块化注册表。

> **当前版本**：`v2.4.1`（提供**图形安装程序**与**单文件绿色便携版**双发行包，见 [Releases](https://github.com/ColdMoonBUG/SSJJ-Tools/releases/latest) 及蓝奏云 [本体目录](https://lyhc.lanzouc.com/s/ssjjtool) / [安装器目录](https://lyhc.lanzouc.com/s/ssjjtoolinstall)）。所有 Python/Qt 运行时、最新 `s994` 武器皮肤库（1,283 武器 / 477 皮肤 / 377 官方染色色卡）、514 桥接资产及代理载荷基线均已自包含内嵌。

---

## 核心特性（v2.3.1）

- **外观与换肤（含皮肤磨损度 + 武器染色盘）**
  - **4399 CDN 实时同步**：直连 `s994`（测试服最新）/ `s3`（正式服）解析 `res_config.xml` + `GameDataBin`（含最新皮肤「血誓」「圣裁」及 9 把新武器）。
  - **皮肤磨损度设置**：完整对齐官方 `shop_skin_worn` 5 档位与 `0.000001 ~ 1.000000` 精度，滑块 + 6 位小数微调 + 快捷档位，开局首帧直接生效。
  - **武器染色盘**：完整对齐官方 9 槽 `#RRGGBB` 协议（主武器标准槽位 `主要1 / 主要2 / 主要3 / 标志` + 扩展槽位），内置 8 套快捷配色、16 常用色块、RGB 自由取色器及 **377 款官方色卡**，开局首帧直接上色。
  - **双阵营自动适配**：自动展开 `RPK天神·极皇`、`屠魔` 等 `_ct`/`_t` 双阵营成对规则，支持成对删除与击杀播报中文名。
- **直播与净化**：内置 `2026-12-14` 新版官方大厅补丁（同时兼容历史版本），保护直播昵称 / 区服 / 战队 / VIP 显示，支持战斗画面净化。
- **冒险模式（自包含 514 通道）**：一键启桥注入、12.2 万条分类型中文物品库、5 项校验 RPC 与实时仓库同步。
- **性能、加速与系统维护**：战斗端 Unity 帧率/画质调节、大厅帧率与动效、本地 CDN 加速与资源预载、第三方准星叠层（实时矢量预览）、环境体检与脱敏诊断导出。

---

## 业务域与功能划分（由 `features.registry.FeatureRegistry` 统一管理）

| 业务域 | 模块 | 路由 | 职责 |
|---|---|---|---|
| **工作台** | 仪表盘与启动 | `dashboard` | 4 项核心 KPI 总览、快捷登录档案、「带换肤启动 / 纯净官方启动」双模式一键启动与操作日志 |
| **外观与体验** | 外观与换肤 | `skins` | 武器建模/官方涂装替换、皮肤磨损度设置、武器染色盘、CDN 频道切换与第三方 Mod |
| **外观与体验** | 直播与净化 | `streamer` | 大厅补丁状态监控、隐私伪装（昵称/区服/战队/VIP）与战斗画面净化 |
| **外观与体验** | 第三方准星 | `aim` | 独立透明叠层准星、实时矢量预览画布、竞技预设与中心偏移微调 |
| **大厅与玩法** | 冒险模式 | `adventure` | 自包含 514 大厅数据通道：一键启桥注入、12.2 万条中文背包索引与 RPC 工具 |
| **大厅与玩法** | 密码房助手 | `crack` | 按频道浏览加密房间 |
| **性能与系统** | 帧率与画质 | `fps` | 战斗端 Unity 帧率上限/画质预设（主位）+ 大厅 SWF 帧率与动效 |
| **性能与系统** | 加速与资源 | `accel`（含 `res` 选项卡） | 双选项卡统一管理本地 CDN 加速服务、大厅缓存目录与战斗资源预载 |
| **性能与系统** | 系统维护 | `tools` | 双选项卡管理环境体检/代理基线、僵尸进程、脱敏诊断导出与版本更新 |

---

## 企业级目录结构

依赖严格单向向下：`core` ← `services` ← `features` ← `toolbox/ui`。

```text
SSJJ-Tools/
├── pyproject.toml         # 统一工程元数据、依赖与 pytest 配置
├── build_exe.py           # 标准便携版 PyInstaller 构建入口（带双基线硬校验）
├── weapon_catalog.json    # 官方武器、皮肤、磨损档位与 377 官方染色色卡目录
├── CHANGELOG.md           # 版本变更记录
├── assets/
│   └── bridge/            # 自包含 514 桥接资产（aressoul.dll / rpc_catalog.json / item_names.json.gz）
├── core/                  # Layer 0：零上层依赖基础设施（paths / store / log / result / events / lifecycle）
├── services/              # Layer 1：外部服务适配器与底层引擎
│   ├── bridge/            # 514 大厅协议桥（wire / amf3 / catalog / item_db / inject / server / battle）
│   ├── data/              # CDN GameDataBin 实时解码与目录服务（cdn_gamedata）
│   ├── engine/            # 本地加速、资源预载、SWF 帧率与路径引擎（cdn_assets / local_cdn / ssjj_paths 等）
│   ├── game/              # 游戏进程与环境服务
│   └── risk/              # 代理与直播补丁服务适配器
├── features/              # Layer 2：业务模块与统一模块注册表（registry / adventure）
├── toolbox/               # Layer 3：应用入口（ssjj_toolbox.py）、后端门面与企业级 UI（ui/）
├── protocol_client/       # 协议编解码、皮肤增量同步与名称索引
├── risk/                  # 托管载荷源码（WeaponSwapper.cs 等）、代理封装、直播补丁与守护模块
├── data/                  # 内置基础索引数据（skin_aliases.json / weapon_models.json）
├── scripts/
│   └── build/             # 图形安装程序与载荷构建脚本（build_installer.py / build_payload.cmd）
├── installer/             # Windows 图形安装向导工程（gui.py / setup.py）
├── docs/                  # 架构与协议文档
└── tests/                 # 全量单元测试、架构守卫、514 回环回归与离屏 UI 冒烟测试
```

---

## 开发测试与构建

```powershell
# 1. 全量回归测试（225 项测试 + 54 项子测试）
pytest -q

# 2. 源码自检（无需手工配 PYTHONPATH）
python toolbox\ssjj_toolbox.py --selfcheck

# 3. 一键构建便携版 EXE + 图形安装程序
python scripts\build\build_installer.py
```
