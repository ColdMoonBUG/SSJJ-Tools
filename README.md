# 生死狙击工具箱（SSJJ Toolbox）

面向《生死狙击》（4399 / Wooduan 微端）的桌面工具箱，采用企业级分层架构（`core ← services ← features ← toolbox/ui`），内置亮/暗双主题界面、实时健康状态栏与统一模块注册表。

## 下载与安装

| 发行包 | 蓝奏云（免密码高速直链） | GitHub Releases | 适用场景 |
| --- | --- | --- | --- |
| **绿色便携版（本体）** | [ssjjtool](https://lyhc.lanzouc.com/s/ssjjtool) | [Releases](https://github.com/ColdMoonBUG/SSJJ-Tools/releases/latest) | 单文件免安装，日常软件内一键热更新 |
| **图形安装程序（Setup）** | [ssjjtoolinstall](https://lyhc.lanzouc.com/s/ssjjtoolinstall) | [Releases](https://github.com/ColdMoonBUG/SSJJ-Tools/releases/latest) | 首次安装、快捷方式创建或大版本重装 |

## 全部功能一览

### 1. 工作台（仪表盘与启动）
- **核心状态总览**：游戏安装识别、代理与载荷基线、环境体检状态与实时操作日志。
- **快捷登录档案**：支持多账号档案保存与快速切换。
- **三模式启动**：
  - **带换肤启动**：自动挂载代理与托管载荷并拉起官方微端。
  - **第三方网页客户端启动**：启动本地 HTTP 网页大厅，直连官服并支持战斗无感重连。
  - **纯净官方启动**：不挂载任何换肤/代理组件，原样启动官方客户端。

### 2. 外观与体验
- **武器与官方涂装换肤**
  - **4399 CDN 实时同步**：直连 `s994`（测试服最新）/ `s3`（正式服）解析 `res_config.xml` 与 `GameDataBin`，自动拉取最新武器与皮肤目录。
  - **双阵营自动适配**：自动展开 `_ct` / `_t` 双阵营成对规则，支持成对删除与击杀播报中文名映射。
  - **皮肤磨损度**：完整对齐官方 5 档位与 `0.000001 ~ 1.000000` 精度，支持滑块、6 位小数微调与快捷档位，开局首帧生效。
  - **武器染色盘**：完整对齐官方 9 槽 `#RRGGBB` 协议，内置快捷配色、常用色块、RGB 取色器与 377 款官方色卡。
  - **扩展外观定制**：支持角色替换、击杀图标、喷漆、大厅背景图与第三方 Mod 导入。
- **直播与净化**：内置官方大厅补丁，支持直播隐私伪装（昵称 / 区服 / 战队 / VIP）、发言屏蔽与战斗画面净化。
- **第三方准星**：独立透明叠层准星，支持实时矢量预览、竞技预设与中心偏移微调。

### 3. 大厅与玩法
- **第三方网页大厅客户端（`protocol_client`）**
  - **大厅与房间管理**：频道/房间列表、点击房号表头升降序排序、鼠标悬停显示房主信息（昵称 / ID / VIP / 模式 / 地图）。
  - **密码房融合爆破**：双击或加入加密房间时弹出统一对话框，支持直接输入密码或一键启动密码爆破（实时进度、随时停止、命中自动进房）。
  - **个人仓库管理**：按品质（传说 → 彩金 → 英雄 → 黄金 → 卓越 → 其它）与发布时间倒序排列，已装备武器直接标注 `已装备在背包 x`。
  - **战斗桥接与中继**：支持战斗端直连、无感重连、观战小号跟随与跨用户房间聊天实时中继（WebSocket / HTTP）。
- **冒险模式（自包含 514 通道）**：一键启桥注入、12.2 万条分类型中文物品库、校验 RPC 与实时仓库同步。
- **密码房助手**：独立的按频道浏览加密房间与密码检测工具。
- **按键宏**：原生 `macro_engine` 按键宏引擎与游戏内输入桥。

### 4. 性能与系统
- **帧率与画质**：战斗端 Unity 帧率上限与画质预设，以及大厅 SWF 帧率与动效调节。
- **加速与资源**：本地 CDN 加速服务、大厅缓存目录管理与战斗资源预载。
- **系统维护与热更新**
  - **双通道热更新**：优先通过蓝奏云免密码直链检查与下载（实时解析直链、`HTTP 206` 断点续传、PE/SHA256 校验、自动重启替换），GitHub Releases 自动兜底（多国内加速镜像并发测速）。
  - **驱动与环境诊断**：内核驱动加载/卸载与状态检测（含管理员权限、Secure Boot、VBS/HVCI 与驱动拦截列表诊断）、僵尸进程清理、代理基线校验与一键导出脱敏诊断日志。

## 业务域与模块路由

| 业务域 | 模块 | 路由 | 职责 |
| --- | --- | --- | --- |
| **工作台** | 仪表盘与启动 | `dashboard` | 状态总览、快捷登录、三模式启动与日志 |
| **外观与体验** | 外观与换肤 | `skins` | 武器/涂装替换、磨损度、染色盘、CDN 同步与自定义 Mod |
| **外观与体验** | 直播与净化 | `streamer` | 大厅补丁、隐私伪装、发言屏蔽与战斗净化 |
| **外观与体验** | 第三方准星 | `aim` | 透明叠层准星、矢量预览与参数微调 |
| **大厅与玩法** | 冒险模式 | `adventure` | 514 桥接注入、中文物品库与 RPC 工具 |
| **大厅与玩法** | 密码房助手 | `crack` | 加密房间浏览与爆破 |
| **大厅与玩法** | 按键宏 | `macro` | 原生按键宏配置与启停 |
| **性能与系统** | 帧率与画质 | `fps` | 战斗端 Unity 与大厅 SWF 帧率/画质调节 |
| **性能与系统** | 加速与资源 | `accel` | 本地 CDN 加速与战斗资源预载 |
| **性能与系统** | 系统维护 | `tools` | 环境体检、代理基线、驱动管理、热更新与诊断导出 |

## 目录结构

```text
SSJJ-Tools/
├── README.md                   # 项目总览与全部功能说明（本文件）
├── docs/                       # 协议与架构文档
└── ssjj-tool/                  # 主工程目录
    ├── pyproject.toml          # 工程元数据与 pytest 配置
    ├── build_exe.py            # 便携版 PyInstaller 瘦身构建入口
    ├── CHANGELOG.md            # 版本更新记录
    ├── weapon_catalog.json     # 官方武器、皮肤、磨损档位与 377 官方染色色卡
    ├── assets/bridge/          # 自包含 514 桥接资产
    ├── core/                   # Layer 0：路径 / 存储 / 日志 / 事件 / 生命周期
    ├── services/               # Layer 1：514 桥 / CDN / 引擎 / 游戏 / 风险适配
    ├── features/               # Layer 2：业务模块注册表
    ├── toolbox/                # Layer 3：GUI 入口、更新器与蓝奏云直链解析
    ├── protocol_client/        # 第三方网页客户端、战斗桥接与聊天中继
    ├── risk/                   # 托管载荷、代理封装、直播补丁与驱动管理
    ├── installer/              # Windows 图形安装向导
    ├── tools/lanzou_upload.py  # 蓝奏云自动登录与双目录上传脚本
    └── tests/                  # 单元测试、架构守卫与冒烟测试
```

## 开发、测试与构建

```powershell
cd ssjj-tool

# 运行测试套件
python -m pytest -q

# 构建瘦身便携版 EXE
python build_exe.py --use-existing-proxy

# 蓝奏云双目录自动上传（需设置 LANZOU_USER / LANZOU_PASS 或复用缓存 Cookie）
python tools/lanzou_upload.py --folder main --file versions\v2.4.1\dist\生死狙击工具箱.exe
python tools/lanzou_upload.py --folder install --file installer\dist\SSJJ工具箱安装程序-v2.4.1.exe
```

版本变更记录请查看 [CHANGELOG.md](ssjj-tool/CHANGELOG.md) 或 [GitHub Releases](https://github.com/ColdMoonBUG/SSJJ-Tools/releases)。
