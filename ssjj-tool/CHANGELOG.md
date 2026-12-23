# 更新记录

## v2.4.0 — 2026-12-23

- **移除硬编码历史基线，改为动态构建清单 `proxy_manifest.json`**：
  - 彻底移除 `risk/proxy_sync.py`、`toolbox/cleanup.py`、`installer/setup.py`、`installer/gui.py` 与 `build_exe.py` 中的 `CANON_MD5` / `CANON_SIZE` 等硬编码历史常量与旧 `v1.2.26` 文案；
  - `build_exe.py` 打包时自动生成随包 `proxy_manifest.json` 记录本次 `hid.dll` 与载荷 hash/size，运行时与安装器均按当前包内清单做真实一致性校验。
- **启动与安装自动清理旧版本残留**：
  - 工具箱启动时自动清理 `%LOCALAPPDATA%\ssjj-toolbox` 中的历史异常标志与过期 `proxy_sync.json`，并自动清理 `battle\*_64` 中不匹配的旧版 `hid.dll`、`version.dll`、`.hid*.dat`、`.ver*.dat` 与 `*.bak`（跳过运行中的战斗目录，完整保留用户皮肤/直播/宏等配置与驱动开关）。
  - 记录 `installed_version.txt`，升级切换新版本时自动记录清理结果。
- **全页面 UI 卡顿修复与性能优化**：
  - 皮肤页新增击杀图标 `QIcon` 内存缓存、内容签名去重、120ms 搜索防抖及预览图原地增量更新；喷漆预览图按 `mtime` 缓存；角色库与同步状态改为后台异步加载。
  - 直播与净化页、背景页、资源页、仪表盘、帧率页、设置页全面异步化并补齐 `_refreshing` 防重入；`log_tail()` 改为尾部 128 KB 切片读取；`skin_pack.available_skins()` 改为 $O(1)$ 索引查询；`lobby_streamer.is_supported_lobby()` 与 `swfpatch.inspect()` 按 `(path, mtime_ns, size)` 缓存并修复文件句柄未关闭问题。

## v2.3.6 — 2026-12-21

- **「宏功能」页支持改键与触发模式**：
  - 每个功能（瞬狙 / 连跳）新增**热键录制按钮**：点击后按下任意键即可绑定（支持 Ctrl/Shift/Alt/Win 组合键，Esc 取消），实时显示如 `Ctrl + Shift + F8`；与另一功能热键冲突时拒绝并提示，按钮自动还原。
  - 新增**触发模式**下拉：`按下触发一次` / `按下触发循环`（按一下开始循环、再按一下停止，对应引擎 `MODE_TOGGLE`）/ `长按循环`（按住循环，`MODE_HOLD`）；默认瞬狙=按下触发一次（F7）、连跳=长按循环（F6）。
  - 热键与触发模式随开关一起持久化到 `macro_profiles.json` 的 `features.<name>.{enabled,vk,mods,mode}`（兼容 v2.3.5 的布尔格式）；`build_quickscope_macro()` / `build_bhop_macro()` 新增 `mode` 参数；运行状态卡实时显示当前配置；急停热键固定 Esc（录制时 Esc 为取消键，不可绑定为功能键）。

## v2.3.5 — 2026-12-21

- **「按键宏」页面重构为「宏功能」：只保留功能开关（启用宏功能 / 瞬狙 / 连跳）**：
  - 移除宏列表、步骤编辑、录制、触发键/模式绑定、窗口过滤与云端预设等全部配置界面，页面只放三枚开关与只读运行状态（引擎状态、游戏内输入桥状态、触发键提示）。
  - **瞬狙**：`build_quickscope_macro()`，按一次 **F7** 触发：右键开镜 → 35ms 后左键开火 → 20ms 后松开左键 → 60ms 后右键收镜。
  - **连跳**：`build_bhop_macro()` 增加每步 25ms 的节奏延时，按住 **F6** 循环；接入游戏内输入桥时按「落地状态」同步起跳，未接桥时等待步骤自动跳过、退化为定时连点空格。
  - 打开任一功能开关会自动开启总开关并同步绑定；关闭总开关立即停用引擎并释放绑定；开关状态持久化到 `macro_profiles.json` 的 `macro_enabled` / `features` 字段。侧栏入口标题同步改为「宏功能」。

## v2.3.4 — 2026-12-21

- **按键宏：接入游戏内输入适配桥（`native/macro_engine/inproc_bridge`），新增「等待客户端状态」步骤与连跳/切枪预设**：
  - 原生引擎 `macro_engine.dll` 重构输入路由：显式 sink → 命名管道（`\\.\pipe\ssjj-macro-peer`）→ SendInput 回退；新增 `STEP_WAIT_STATE=9`（`vk=状态id`、`x=期望值`、`delay_ms=超时`，0=只查一次）、`EVT_SINK_STATE_CHANGED=6`（detail 1=连上 / 0=断开）以及 `macro_set_peer / macro_bridge_connected / macro_set_state_query / macro_set_input_sink / macro_get_peer_stats` 导出。
  - 修复本次新代码中的缺陷：连接状态事件 detail 位错位；`STEP_WAIT_STATE` 超时 0 时死循环、无桥时白耗完整超时、`aborted` 后仍执行剩余步骤；管道读在超时后复用仍 pending 的 OVERLAPPED；在 OVERLAPPED 句柄上以空 OVERLAPPED 读写；状态应答槽陈旧值；管道断开时按键卡住（桥侧断线自动 `Reset()`、写失败即回退 SendInput）；`macro_set_peer` 建管道失败不重试；持锁调用用户 `is_active` 回调。
  - `inproc_bridge` 已按本机 `battle\5_64` 托管程序集实编通过（`SSJJMacroBridge.dll` 随包放在 `assets/macro/`）：`ToUnityKey` 补齐 F1–F12 / 方向键 / 编辑键 / 小键盘 / 修饰键 / OEM 标点映射；适配器释放不再清空按下沿（修复快速点按丢键）、`AnyKeyDown` 计入鼠标按下沿（游戏 `InputCollector` 仅在该分支内查询 `GetMouseButtonDown`）、`Install/Uninstall` 保存并恢复原设备（`UnityInput`）、`ClientState` 直接读取 `PlayerEntity.OnGround()` 与 `currentWeapon.Index`；管道客户端改用 `PeekNamedPipe` 非阻塞轮询；`build.cmd` 仅在参数非空时传 `-p:`，`Directory.Build.props` 默认路径修正；`build.bat` 自动补 Windows SDK 的 INCLUDE/LIB。
  - 工具箱宏页面：初始化引擎后自动 `set_peer("ssjj-macro-peer")` 并显示「游戏内输入桥」连接状态；步骤编辑对话框支持配置等待状态（状态 / 期望值 / 超时）；`macro_engine.py` 新增 `EVT_SINK_STATE_CHANGED`、`state_wait_step`、`build_bhop_macro`、`build_quickswitch_macro` 并修复 `set_input_sink` 传入普通函数时的类型错误。

## v2.3.1 — 2026-12-18

- **修复武器染色盘与磨损度首次开局加载未生效（需切刀再切回才上色）的问题**：
  - 根因：开局首帧加载初始主武器时，客户端直接读取 `NetData.BaseWeaponData.DyeingColor` 与 `NetData.PlayerEntityData.DyeingColor`（早于首次切枪触发 `CopyToWeaponComponent` 写回），导致首帧读到空染色字符串，切刀再切回时才触发第二次加载生效。
  - 在 `WeaponSwapper.cs` 中新增 4 个零递归底层字段读取型 IL Hook：`NetData.BaseWeaponData.get_DyeingColor()`、`NetData.PlayerEntityData.get_DyeingColor()`、`NetData.BaseWeaponData.get_WeaponWorn()` 与 `NetData.PlayerEntityData.get_CurrentWeaponWorn()`，并在命中时同步回写底层 `_dyeingColor` 字段（自动令 `DyeingColorSpecified == true`），同时为 `PlayerEntity.GetCurrentWeaponDyeingColors()` 增加 `FirstPersonUnityObjects.WeaponName` 兜底，确保开局首帧持枪即直接上色与套用磨损度（重编基线：`System.Configuration.Install.dll` 156,160 B / `hid.dll` 186,880 B）。

## v2.3.0 — 2026-12-18

- **新增皮肤磨损度设置与武器染色盘（全链路打通 UI / 配置 / 战斗端零开销 IL Hook）**：
  - **皮肤磨损度设置**：完整对齐官方 `shop_skin_worn` 5 档位与 `1 ~ 1,000,000`（`0.000001 ~ 1.000000`）精度（崭新出厂 / 略有磨损 / 久经沙场 / 战痕累累 / 破损不堪），支持滑块 + 6 位小数微调 + 档位快捷预设，并支持在不更换建模/皮肤时单独覆写磨损度。
  - **武器染色盘**：完整对齐官方 `DyeingPosType` 9 槽 `#RRGGBB` 协议（主武器标准槽位 `主要1 / 主要2 / 主要3 / 标志` + 扩展槽位 `次要1~3 / 灯光`），内置 8 套快捷配色方案、16 常用快选色块、自由 RGB 取色器，以及从 4399 CDN `s994` GameData 实时同步的 **377 款官方色卡**，并自动标注 90 把官方支持染色武器（`inDyeing`）。
  - **战斗端运行时支持**：升级 `WeaponSwapper.cs`（重编 `System.Configuration.Install.dll` 152,064 B 与 `hid.dll` 182,784 B，同步更新 `proxy_sync` / `installer` 基线校验并归档 v1.2.26 备份至 `_archive/canon-v1.2.26/`），在既有 `CopyToWeaponComponent` 两个 IL Hook 中零额外开销覆写 `Worn` / `CurrentWeaponWorn` / `WeaponWorn` 与 `DyeingColor`，并新增 `PlayerEntity.GetCurrentWeaponDyeingColors()` IL Hook（均受 `self_only` 开关保护且退出时自动完整还原）。

## v2.2.4 — 2026-12-18

- **修复外观页双阵营武器规则无法点击「删除选中」的缺陷**：
  - 补全 `toolbox/ui/pages/skins.py` 缺失的 `import skin_swap`（此前点击删除 `rpk_legend_ct`/`t`、`awm_legend_ct`/`t` 等双阵营规则时在槽函数内抛出 `NameError` 被静默吞掉），现在点选警/匪任意一行均可一键成对删除双阵营规则。

## v2.2.3 — 2026-12-18

- **彻底修复 RPK天神「极皇」换肤在局内无效果的缺陷**：
  - 根因：RPK天神为双阵营武器（`rpk_legend_ct` / `rpk_legend_t`），其「极皇」皮肤在战斗端仅存在 `skin_rpk_legend_empire_ct` 与 `skin_rpk_legend_empire_t` 两个阵营资源包（不存在无后缀的 `skin_rpk_legend_empire`）；冷加载模式下（`factory=False`）v1.2.26 基线载荷仅对 `awm_legend` 自动补齐 `_ct`/`_t` 后缀，导致 `rpk_legend_ct` / `rpk_legend_t` 错误绑定到了不存在的 `skin_rpk_legend_empire`。
  - 修复 `toolbox/skin_swap.py`：新增双阵营皮肤识别（自动从 `bundle_index.json` 发现全部 `_ct`/`_t` 成对皮肤，含 `skin_rpk_legend_empire` 与 4 款 `skin_awm_legend_*`），保存规则时自动规范化并展开为显式 `_ct -> *_ct` 与 `_t -> *_t` 成对规则，同时补齐缺失的中文武器名/皮肤名（供击杀播报显示）并扩展 `ensure_bundles_cached()` 覆盖 `_ct`/`_t` 资源包。
  - 同步更新 `toolbox/ui/pages/skins.py`（支持 `_ct`/`_t` 皮肤中文名回显、选中编辑回填与成对删除）及 `risk/payload/WeaponSwapper.cs` 源码，保持 v1.2.26 稳定基线二进制零改动即可直接生效。

## v2.2.2 — 2026-12-17

- **彻底修复直播模式大厅 ID 与 VIP 显示替换失败**：
  - 根因：官方大厅在 2026-12-14 升级为 `Lobby_9cb12ebb9fd9ad56456b88274b842abb.swf`，而 `risk/lobby_streamer.py` 仍锁定旧版 `eccd118a` 补丁基线，导致登录拦截 `/s*/lobby_truly.php` 时触发 `STREAMER-BOOTSTRAP unavailable`，大厅退回未补丁原版而显示真实 ID、VIP 与战队。
  - 生成并随包内置新版官方大厅增量补丁 `risk/data/lobby_streamer_9cb12ebb_report.bsdiff`（保留全部 8 类直播钩子：昵称、VIP、战队、区服、入房提示、战绩面板等），并升级 `risk/lobby_streamer.py` 支持多版本基线自动识别（同时兼容新 `9cb12ebb` 与旧 `eccd118a`），且在官方更新大厅后自动重建变体，不再因旧记录报「检测到未恢复的实验大厅记录」。
  - 修复 `risk/streamer_fix.py` 缺少 `services/engine` 路径及 `services/risk/__init__.py` 误调不存在的 `inspect()` 导致直播页补丁状态不准确的问题，并在直播页增加「本地加速 / HTTPS 拦截未开启」明确提示。

## v2.2.1 — 2026-12-17

- **接入 4399 官方 CDN 实时皮肤数据拉取（支持测试服 `s994` / 正式服 `s3`）**：
  - 新增 `services/data/cdn_gamedata.py`：直连 `https://cdn.4399ssjj.com/<channel>/config/res_config.xml` 获取最新 `<gameDataBin>`，按客户端真实加密规格（`swfDecode` 密钥 `3.1415` 每 1024B 偏移 `0x5B` 异或 + 双层 zlib 解压 + AMF3 解码）解析 `shop_weapon` 与 `shop_skin` 全量数据并增量校验 MD5 自动落盘。
  - 更新 `protocol_client/skin_sync.py`、`toolbox/skin_swap.py`、`core/paths.py` 与 `protocol_client/skin_source.py`：优先读取 CDN 同步后的最新 `data/weapon_catalog.json`，支持热清空缓存即时生效，同时修复 `skin_swap.py` 中 `import core` 包名遮蔽及 `skin_sync` 复用 514 桥实例。
  - 更新「外观与换肤」页面（`toolbox/ui/pages/skins.py`）：新增数据源频道切换下拉框（`测试服 s994（最新）` / `正式服 s3`）与「立即拉取最新皮肤」按钮，拉取完成后直接提示新增皮肤/武器名称并刷新目录。
  - 随包内置的 `weapon_catalog.json` 已同步至 `s994` 最新版（1,283 把武器 / 477 款皮肤），新增 **血誓（誓言 `oath_sniper`）**、**圣裁（破鸿 `hammer_machinegun`）** 2 款新皮肤，以及 **镇魂•终焉/传承/起源**、**游隙•贰/壹/游隙**、**势能波动**、**窜天猴**、**岚隼** 9 把新武器。

## v2.2.0 — 2026-12-16

- **企业级 UI 设计层全面重构**：
  - 废除遮挡正文、持续截屏模糊的底部浮动胶囊栏，重构为标准企业级桌面布局：**左侧 4 大业务域分组导航栏**（工作台 / 外观与体验 / 大厅与玩法 / 性能与系统）+ **顶部健康状态栏**（权限、加速、hosts、514 桥实时指示）+ **统一语义设计令牌（亮/暗双主题）** + **底部状态栏**。
  - **仪表盘与启动**：升级企业级 Hero 横幅（明确区分「带换肤启动」与「纯净官方启动」）、4 项 KPI 指标块、左右双栏快捷登录与操作日志。
  - **第三方准星**：彻底修复几何控件网格重叠缺陷，新增**实时矢量预览画布**（`CrosshairPreviewCanvas`），消除切换预设时 14 次冗余写盘，并将叠层关闭接入 `core.lifecycle`。
  - **外观与换肤 / 冒险模式 / 直播与净化**：把误放在冒险页的「立即刷新皮肤表」归位到外观页；直播页新增大厅补丁健康状态；冒险模式页面保持纯粹的 514 通道控制台。
  - **帧率与画质**：修复大厅动效徽章永久停留在「检查中」的缺陷，按实际影响优先级将战斗端帧率与画质置于主位。
  - **加速与资源 & 系统维护**：通过企业级选项卡（`EnterpriseTabs`）将原隐藏的「资源库」整合进「加速与资源」（消除重复目录输入框并保留 `res` 路由兼容），将「系统维护」6 张卡片规整为双选项卡。
- **企业级工程目录标准化**：
  - 引入 `pyproject.toml` 统一管理元数据与测试路径，将根目录 7 个散落引擎脚本收口至 `services/engine/`，清理次级构建脚本至 `scripts/build/`，清理 `dist/` 历史杂项；
  - 修复 `toolbox/backend.py` 中 `import core` 被 `core/` 包遮蔽导致战斗资源预下载失效的隐藏缺陷。

## v2.1.0 — 2026-12-16

- **项目文件全面整理**：
  - 仓库根目录与 `ssjj-tool/` 散落的临时补丁/探测脚本、旧副本 `last/` 及历史研究目录统一安全归档至 `_archive/`；
  - 消除 `core.py` 与 `core/` 包名遮蔽冲突（改名 `cdn_assets.py` 并修复 `ssjj_boost` 导入）；
  - 移除 `toolbox/ui/pages/` 下 6 个已停用的历史遗留页面（3,549 行死代码），新增 `pytest.ini` 实现零冲突开箱测试。
- **底层正规工具箱分层架构重构**：
  - 完善 `core/` 零上层依赖基础设施：`paths`（统一路径与资产解析）、`store`（原子 JSON）、`log`、`result`（统一 `ServiceResult` 契约）、`events`（线程安全 `EventBus`）、`lifecycle`（服务注册与逆序优雅关闭）；
  - 建立 `services/`（`bridge`、`data`、`game`、`risk`）与 `features/`（正式模块注册表 `FeatureRegistry` + `features.adventure`）；
  - `MainWindow` 由 `FeatureRegistry` 统一装配全部 10 个功能页；`Worker` 新增 `error` 信号消除静默吞异常；`shutdown_all` 经 `core.lifecycle` 统一关闭 514 桥与后台守护。
- **彻底修复冒险模式（514 大厅数据通道）**：
  - 将 514 桥接代码、`aressoul.dll`、`rpc_catalog.json` 及 12.2 万条分类型中文物品名表（`item_names.json.gz`）完全自包含迁入 `services/bridge/` 与 `assets/bridge/`，彻底解除对外部目录的依赖；
  - 修复 `BridgeServer._read_loop` 在 0.5 秒空闲超时时被 `except OSError` 误断开 DLL 连接的致命缺陷；
  - 修复 `aressoul*.dll` 注入检测、`find_pid` 中文 Windows GBK 编码问题、先启 514 监听再注入的生命周期顺序及状态检查端口冲突；
  - 修复 `storage_snapshot` 实时版本等待与离线快照兜底，对齐 `dragoonEquip`、`dragoonIntoBattle`、`useStoragePack`、`getDragoonChipDecompose`、`getDragoonChipRestructure` 全部 5 项 RPC 真实参数格式，并修复武器模型资产解析。
- **基线还原与全面回归测试**：
  - 还原 v1.2.26 规范载荷基线 `System.Configuration.Install.dll`，与 `hid.dll` 双基线通过构建期硬校验；
  - 修复 6 项既有测试失败，新增 `test_core_framework`、`test_architecture`、`test_adventure_mode`（真实回环 TCP 模拟 DLL）与 `test_gui_smoke`，全量 203 项测试 + 51 项子测试 100% 通过。

## v2.0.22 — 2026-12-16

- 修复「直播模式在 12-14 大厅更新后失效、左上角显示真实昵称/VIP/战队」：
  根因是大厅补丁按旧版大厅 SWF 重新编译（delta 改写整段 ABC），`_BASE_SHA256` 不匹配后
  `lobby_streamer.install()` 直接失败。
- 新增 `risk/streamer_fix.py`：`status`（看 paras/补丁记录/可用旧大厅）、`rollback --apply`
  （回退到仍可用的旧补丁大厅，自动备份 paras.dat）、`restore --apply`、`install --file`（安装新打补丁的大厅）。
- 用 ffdec 从**新版大厅**（`Lobby_9cb12ebb…swf`）重建了带配置入口的补丁版
  `Lobby_a072054b882bba3928fefc9c29c9b5ce.swf`（校验：解压正常、含 `__ssjj_streamer_config__`、
  文件名 md5 与内容一致），已把 `paras.dat` 指过去；`local_cdn` / `mitm` 都会返回该配置
  （`{"enabled":true,"fake_name":"记得早点退游",...}`）。
- `lobby_streamer_prototype` 允许把 `--config` 传 http(s) 端点（重建补丁用）。

## v2.0.21 — 2026-12-15

- 新增 `protocol_client.weapon_assets`：解析战斗端模型包**内部资产**（包内 `gun.wmdl / model.wmdl`、
  `gun.anm / hand_man.anm / hand.DAE.action`、特效与 UI 配置），可增量、可单包扫描；全量 1494 个包 27 秒完成，
  实测「有模型 301 / 有动画 1428 / 有配置 1489」，产物 `data/weapon_assets.json`。
  这补上了 `WeaponTable` CSV 不在客户端留下的缺口（CSV 未随客户端分发，已核实）。
- `weapon_models.sync` 现在也把「皮肤所属变体武器」合并进 `skin_models.json`（3 → **255** 个代码）。
- 冒险模式页新增：「模型包 N 个 · 已解析资产 M 个」状态行 + 「查看模型资产」按钮
  （选行 → 显示模型包大小、模型/动画/配置清单；未批量扫过则现场解析该包）。

## v2.0.20 — 2026-12-15

- 新增战斗端「建模」索引 `protocol_client.weapon_models`：扫大厅模型包 `<代码>_<md5>`（1562 个 → 1493 个有效），
  生成 `data/weapon_models.json`；实测 catalog 武器 1274 个中 1254 个本地有模型、皮肤变体 256 个中 252 个有模型，
  另有 **239 个 catalog 未收录的模型代码**（新武器/新皮肤的第一手信号）。
- `skin_sync` 接入模型包统计：状态新增 `model_bundles`、`unknown_model_codes`，外观页状态行显示「模型包 N」。
- 新增 `core/` 底层：`paths`（统一数据/游戏/缓存路径）、`store`（原子 JSON 读写）、`log`（统一日志出口），
  皮肤相关模块改为优先走 `core.paths`，数据落点统一到 `ssjj-tool/data`（修复此前写到 `toolbox/` 的问题）。
- 新增架构评审 `_goal_battle/TOOLBOX_ARCH_REVIEW.md`：16 页/152 后端函数/19 个 risk 模块/26 个协议模块盘点，
  六层目标架构（protocol ← services ← features ← ui/app，core 横切）与四阶段迁移计划。

## v2.0.13 — 2026-12-14

- 新增「冒险模式」页：注入微端后读实时库存（类型/数量/装备位可筛可搜），支持一键装备、
  带配置进战斗、批量开礼包、芯片分解/合成、库存导出。数据通道是 514 桥，所有动作都是发 RPC，
  不做本地伪造。
- 新增统一名称索引 `protocol_client.name_index`：一次搜遍武器/皮肤/皮肤箱/道具/称号，
  结果标注 `[类型]`。用于排查「游戏里有、工具箱搜不到」——例如「圣裁」实际是
  「终罪（断罪）」线的称号（`shop_item_personalise` type=2，+HP20000/+MP7000），
  不是破鸿皮肤；破鸿此刻名下有且只有「暴走」。
- 新增皮肤补录层 `data/skin_aliases.json` + `protocol_client.skin_aliases`，
  `skin_swap.load_catalog()` 会合并补录。配合 `python -m protocol_client.mp_bridge discover --apply`，
  库存里出现而官方表没有的条目可自动补名，无需等表更新。
- 注入器吸收 mysterious_power 的长处：新增 `pe_exports_remote()`，本地读不到 mono 文件时
  直接在目标进程内存里反射导出表（对自身进程校验：1636/1636 导出项、0 差异）。
- 打包：`mpb` 包、RPC 目录与 `aressoul.dll` 一并进包，冒险模式在绿色版里可用。


## v1.2.26 候选版 — 2026-12-03

- 修复大厅直播模式及战斗结束战绩昵称未替换：将大厅配置请求地址由相对路径 `/__ssjj_streamer_config__.json` 改为完整同源地址 `http://cdn.4399ssjj.com/__ssjj_streamer_config__.json`，避免 Adobe AIR 将相对路径解析到 `app:/` 本地目录导致读取失败；旧缓存清单自动触发重建。

## v1.2.25 候选版 — 2026-12-03

- v1.2.24 实战日志确认代理和载荷正常进入对局，约 92 秒后出现“检测到第三方程序”，Windows 同时记录 `npggNT64.des_unloaded+0xFB3F` 执行访问冲突。该崩溃偏移与 12 月 1 日两次转储完全相同。
- 修正 `Loader.NpggState()` 的诊断探测：只查询模块是否已加载，不再主动 `LoadLibraryA("npggNT64.des")` 改变保护模块生命周期；增加回归测试。
- 此修复针对可复现的已卸载模块崩溃模式。弹窗检测的直接触发点仍未由日志证明，需在真实对局中验证。

## v1.2.24 候选版 — 2026-12-03

- 基于 v1.2.23 稳定发布包核对进局加载链路；修正代理仍查找旧 `SsjjRisk.Loader`、当前载荷已改为 `System.Configuration.Internal.Loader` 的失配。
- 打包时强制执行与源码构建相同的载荷检查和字符串处理；入口缺失、处理失败或运行时意外引用 MonoMod、Harmony、Cecil 时立即停止构建。
- 增加代理、远程注入器、载荷入口与代理自身识别标记的一致性测试。v1.2.23 发布包保持原样；v1.2.24 尚需实际进局验证。

## v1.2.19 候选版 — 2026-12-02

- 修复新版本目录缺少大厅缓存时直播模式补丁未加载：登录入口根据官方大厅文件名即时准备替换版，遇到旧记录或缺失变体自动重建，校验文件摘要与大厅版本后才切换。
- 直播模式自动保存会准备大厅显示；缓存尚未到位时仍先准备微端标题栏，待登录请求到达再生成大厅文件。
- 战斗内“最佳杀敌”与团战最佳杀敌使用独立数据包，现只在本机玩家名字匹配时替换展示昵称。
- 已通过离线测试与当前大厅资源构建校验；大厅画面与对局实测仍需在新版重登后确认。

## v1.2.18 候选版 — 2026-12-02

- 普通版强杀改为显式开启；启动工具箱不再自动结束官方战斗端、微端或保护进程，也不再强制关闭其他工具箱窗口。
- 载荷入口使用原子门闩避免重复安装强杀钩子。
- 启动清理保留最近 14 天的崩溃转储，不终止可能持有对局连接的 MicroClient；退出兜底改用线程安全的 Event 等待最多 20 秒。
- 直播模式配置回填不再触发自动启用；输入时只保存配置，大厅文件在启动恢复阶段准备。画面净化删除加载背景图开关及对应 Hook，旧配置中的值不再生效。
- 当前修复尚未经过真实对局验证，不能据此宣称已解决第三方工具检测。

## v1.2.17 测试版 — 2026-12-02

- 停用独立本地大厅：工具箱只保留官方客户端启动入口；新 EXE 不再打包独立大厅代码、网页和私服 UI 资源，仓库保留研究源码。
- 注入载荷在打包版中优先使用当前 EXE 内的版本，避免旧版留在数据目录的 DLL 覆盖新修复；开发者可显式设置 `SSJJ_PAYLOAD_OVERRIDE=1` 使用外部载荷。
- 官方客户端载荷不再编入或启动独立大厅的 `GGRelay` 实验线程；只打包已编译的载荷 DLL，不随 EXE 携带实验源码。
- 当前修正只消除确定的版本覆盖与多余中继问题；“检测到第三方工具”的触发点尚未由实战证实，仍需同一局的弹窗时间与诊断日志对齐。

## v1.2.16 测试版 — 2026-12-02

- 按官方创建房间代码修正人数参数：`limitNumber` 直接使用所选人数，`gameLimitNumber` 由官服回包确定；允许观战不再擅自增加两个席位。创建房间界面默认关闭观战，说明改为由官服分配席位。
- 战斗代理诊断区分对端关闭、帧长度异常及主动停止；额外记录官方战斗进程的运行时长与退出码，方便与 Unity TCP 断线时间对齐。日志仍不保存账号、票据或昵称。
- 目前没有本版的真实对局日志，进局短时间断线的原因及是否解决仍待实战验证。

## v1.2.15 测试版 — 2026-12-02

- 战斗启动参数改用官服当次 `hall_config.xml` 下发的外部服务、统计、场景代理与直连 ISP 配置，并按官方默认值处理语音控制开关。
- D3D11 与全屏独占/无边框窗口模式现在读取账号设置的原始字段；房间内切换本机阵营后同步大厅角色状态。
- 这些改动减少了本地端与官方大厅启动参数的差异；短时间断线是否解决仍需实战日志确认。

## v1.2.14 测试版 — 2026-12-02

- 战斗启动严格等待官服 `loginBattle` 令牌和 Stage-1 登录成功；缺失或被拒绝时停止启动并在大厅显示原因，避免启动后立刻断线。
- 修复频道断开后房间状态轮询可能延迟处理开局票据的问题；战斗端启动失败会在房间页面直接提示。
- 同账号实例锁随页面内登录、切换账号和退出登录更新；切换会话后旧开局票据不能启动战斗端。
- 新增本地端协议覆盖表，标出已实现、已验证及仍待实测的流程。短时间断线根因仍需新版对局日志确认。

## v1.2.13 测试版 — 2026-12-02

- 按官方 `FakeGameNetworkStack.connect` 修正 Stage-1 登录：假大厅连接不发送 `NpGray=true`；该字段只在 Unity 战斗连接启用时发送。进局断线是否因此消失仍需实战确认。
- 延续 v1.2.12 的频道恢复、代理回调、诊断日志和本地大厅界面调整。

## v1.2.12 测试版 — 2026-12-02

- 本地客户端进局断线排查：Unity 日志显示战斗 TCP 连接由对端先关闭。修复已关闭频道连接未重连、开局通知后立即断开导致票据丢失等本地时序问题，并阻止同一账号重复启动新版大厅实例。
- 补全战斗 Stage-1 代理的 `getFriendlyFlag` 默认回应；记录登录结果、战斗令牌是否存在、代理请求和连接结束时间到 `local_client_protocol.log`。日志不写账号、票据、签名或玩家昵称。
- 本地大厅改为更宽的桌面布局，统一导航、模式卡片、仓库和房间面板的色彩、间距与字体。
- 断线是否消失仍需用此版实战复测；当前日志只能证明对端关闭 TCP，不能确定对端关闭的具体原因。

## v1.2.11 测试版 — 2026-12-02

- 本地客户端进战斗时保持 Stage-1 大厅代理连接在线并完整等待 `CallBackLoginData`，按官方 `onGetRoomInfo` 协议回传频道与房间展示号，修复局内 Tab 房间号空白。
- 从官方账号设置的 `otherSettingString.killIcon` 读取四类自我击杀图标；设置缺失时回退至战斗端内置默认图标（`defaultkill` / `headshot` / `knifekill` / `defaultkill`），修复击杀图标不显示。
- 修复直播模式开启区服伪装或跨服前缀时 `myPlayerEntity.basicInfo.Current.PlayerName` 未同步携带 `[区服]` 前缀的问题，使死亡分析面板 `StrokeAnalysisModel` 与 Tab 本机行高亮均能精确匹配 `BeKillPlayerName`，消除被击杀时残留预制体占位符 `Robot9527` 的显示异常；同时保持日志零玩家昵称记录。

## v1.2.9 测试版 — 2026-12-01

- 新增“画面净化”页，A/B 包点白色场景标记、队友头顶名字和战斗启动加载背景图分别独立开关，默认全部关闭。
- 包点净化只隐藏本地画面，保留下包区域判定；队友名字净化不修改 Tab 计分板。
- 开关在退出并重新启动战斗端后生效；本版已通过组件级检查，实战显示仍待验证。
- 已知：使用替换规则的进局流程曾出现微端 `NP check error 620`；同一组规则重试可正常运行，触发条件尚未确定，本版不宣称解决检测提示。

## v1.2.8 测试版 — 2026-12-01

- 修正武器专属 UI 将空信息误判为已加载的问题；目标建模缺少 UI 布局或逻辑资源时保留原武器对应字段。
- 前三次本机被击杀时记录原始武器和皮肤编号，便于区分游戏下发数据缺失与本地 UI 加载失败；日志不记录玩家昵称。

## v1.2.7 — 2026-12-01

- 更新入口改为蓝奏云目录，仅保留“检查更新”和“打开更新”。
- 检查更新读取带提取码的目录并按版本号选择最新 EXE；打开时再解析临时链接。直链遇到网页验证时可继续在浏览器操作，解析失败时回退到文件页或目录。

## v1.2.6 — 2026-12-01

- 直播模式：对局右上角击杀、被击杀、助攻和连杀通报使用与 Tab 一致的两字符区服前缀，例如 `[联1]`；区服切换后同步更新。
- 直播模式：微端窗口左上角显示完整区服名，不再给区服加方括号。
- 外观选择：新增“新上架”武器分类，武器和皮肤按官方物品编号从新到旧排序。编号是上架先后的近似依据，原始数据没有日期字段。
- 资源加速和诊断：补齐资源下载入口、下载路径设置与战斗加载日志信息。
- 仓库整理：源码与构建物分离，本地版本产物放在 `versions/v<版本>/`；旧生成脚本和临时文件退出源码仓库。

已知情况：一次战斗加载异常的转储显示 GameGuard 模块中的单步异常发生在本地载荷加载期间。本版本没有验证该冲突已经消失。
