# v1.2.0 诊断报告与源码根因排查记录

## 1. 报告归属确认

| 诊断报告 | 会话时间 | 工具箱版本（第 7 行） | 归属结论 |
|---|---|---|---|
| `d:\Desktop\SSJJ诊断-20261127-003653.txt` | `2026-11-26T23:14:55` ~ `2026-11-27T00:36:55` | `D:\Ccode\ssjjmeihua\ssjj-tool\release\生死狙击工具箱-1.1.10.exe` | 基线对照版（`1.1.10`） |
| `d:\Desktop\SSJJ诊断-20261127-102959.txt` | `2026-11-27T10:20:14` ~ `2026-11-27T10:30:02` | `D:\Ccode\ssjjmeihua\ssjj-tool\release\生死狙击工具箱-1.2.0.exe` | **目标版本（`1.2.0` 本地测试预览版）** |

---

## 2. `SSJJ诊断-20261127-102959.txt`（1.2.0）全节拆解

### 2.1 会话与环境元数据（第 1–8 行）
- 工具箱：`D:\Ccode\ssjjmeihua\ssjj-tool\release\生死狙击工具箱-1.2.0.exe`，PID `26648`，`frozen=True`（第 4、7、2483 行）。
- 系统：`Windows-10-10.0.19044-SP0 build=19044`，Python `3.12.3`（第 5–6 行）。

### 2.2 游戏文件与代理残留状态（第 9–52 行）
- `game_dir=C:\Program Files (x86)\Wooduan\SSJJ-4399`（第 10 行）。
- **关键异常**：`proxy_source=C:\Users\Administrator\AppData\Local\Temp\_MEI182122\risk\proxy\version.dll`（`size=103936`, `md5=cc18d561b5d07b0e0c1544e013185057`）（第 11 行）。`1.2.0.exe` 打包并释放的仍然是 `version.dll`，并非计划中的 `hid.dll`。
- 8 个区服目录（`battle\2_64`、`5_64`、`8_64`、`9_64`、`10_64`、`11_64`、`12_64`、`16_64`）全部输出：`status=ARMED|LEGACY_VERSION_RESIDUAL exe=present hid.dll=missing hid_dat=none hid_bak=none version.dll=present(match=True)`（第 15–38 行）。
- `proxy_state.json` 共 8 条记录，全部为 `has_hid=False has_dll=True`（第 43–51 行）。
- 存在崩溃转储：`C:\Users\Administrator\AppData\Local\CrashDumps\MicroClient.exe.17468.dmp`（`size=5119925`, `modified=2026-11-27T10:29:57.783+08:00`）（第 52 行）。

### 2.3 Windows 应用程序崩溃事件（第 54–185 行）
1. **`MicroClient.exe` 挂死与崩溃（`10:29:55` ~ `10:29:57`）**（第 55–140 行）：
   - `AppHangB1`（event id `1001`/`1002`，PID `0x78fc`）与 `APPCRASH`（event id `1000`/`1001`，PID `0x443c` = `17468`）。
   - 异常代码：`0xc0000005`，错误模块：`MicroClient.exe`（`1.0.1.477`），错误偏移量：`0x000000000006c4b9`。
2. **`SSJJ_BattleClient_Unity.exe` 崩溃（`10:24:02` ~ `10:24:04`）**（第 142–185 行）：
   - 事件名称：`BEX64`（event id `1000`/`1001`），PID `0x97c` = `2428`。
   - 异常代码：`0xc0000005`，错误模块：`npggNT64.des_unloaded`（`2026.10.9.1`），错误偏移量：`0x000000000000fb3f`。

### 2.4 VBS / DLL 加载策略与安全环境探针（第 187–223 行）
- `VBS status=0; security_services_running=0`，无代码完整性事件（第 188–189 行）。
- `KnownDLLs: count=32 has_hid=False has_version=False`；`SafeDllSearchMode=<unset>`；`IFEO` 未设置；`AppCompatFlags\Layers(HKCU)` 仅有一条旧路径 `D:\SSJJ-4399\WDlauncher.exe`（第 193–197 行）。
- 本机杀软：Windows Defender（`0x62100`）；`Security-Mitigations/KernelMode` 仅记录 `GameMon64.des` / `GameMon.des` 的动态代码阻止，未拦截工具箱或战斗端（第 199–210 行）。
- `battle\*` 文件属性探针再次确认 8 个目录均为 `hid.dll(missing) | version.dll(size=103936 ... attrs=normal motw=none)`（第 215–223 行）。

### 2.5 游戏与工具箱运行日志（第 225–2853 行）
1. **`MicroClient64\debug.log`（第 227–1614 行）与 `launch.log`（第 2364–2370 行）**：
   - `10:20:50` 工具箱记录：`官方启动 MicroClient.exe args=https://my.4399.com/yxssjj/wd`（第 2366 行）。
   - `MicroClient64\debug.log` 第 235 行显示：`started with platform localtest, args: https://my.4399.com/yxssjj/wd`。
   - 随后登录进大厅（`pid=17468`）并拉起 `WDlauncher.exe` 启动战斗端 `SSJJ_BattleClient_Unity.exe`（`pid=2428`，`battle\10_64`）。
2. **`battle\10_64\log\debug.log`（第 1627–2185 行）**：
   - `10:21:49,931` 战斗端启动，成功加载武器/皮肤 AssetBundle 并进入对局（`StartStageEnum.GameStart` 于 `10:21:54,293`，第 1906 行）。
3. **`proxy.log`（第 2373–2383 行）与 `risk_mode.log`（第 2455–2470 行）**：
   - `pid=2428` 加载 `version.dll`，后台线程将其自重命名为 `.ver.dat`，摘除三条 LDR 链后注入 `SsjjRisk.Loader.Load()`（第 2375–2383 行）。
   - `risk_mode.log` 第 2460 行探针：`version=C:\Windows\System32\version.dll`（LDR 路径伪装生效）；第 2465 行在 `10:24:12` 补回 1 个代理文件。
4. **`risk_inject.log`（第 2386–2443 行）**：
   - `10:21:49.417` `Loader.Load()` 进入 `pid=2428`（第 2388 行）。
   - 首次调用 `KillGuard()` 与 `DowngradeAce()` 时 `Assembly-CSharp` 尚未加载，均返回 `False`（第 2391–2396 行）。
   - **关键故障（第 2397–2399 行）**：
     - `[exit] wantsToQuit 挂不上（Unity 版本或反射失败）`
     - `[exit] quitting 事件挂不上（不影响，wantsToQuit 已兜住）`
     - `[exit] 只剩 WndProc 兜底，已挂 0 个窗口`
   - `10:21:49.532` 热加载配置：`enabled=True self_only=True killfeed_sim=True rules=5`（第 2402 行）。
   - `10:21:49.664–.677` 第 2 次重试命中 `RuntimeCheatGuard`（9 处）和 `AceClientManager`（`ACE 策略=teardown`，4 处）（第 2405–2425 行）。
   - `10:21:49.826` 安装 `KillPlayerInfoDataHandler.Handle(KillPlayerInfoData)`（第 2426 行）。
   - `10:21:51.541–.558` 安装 8 个 `WeaponSwapper` IL Hook，冷加载线程退出（第 2427–2443 行）。
   - **全程无 `[restore]` 日志**，证明 `RestoreEverything()` 从未触发。
5. **`sessions\session-20261127-102014-26648.log`（第 2481–2829 行）**：
   - `10:20:50.710` 一键启动请求 `weapon=pistol_frozen_air skin=skin_pistol_frozen_air_graffiti`（第 2520 行）。
   - `10:24:03.278` 第二个战斗端 `SSJJ_BattleClient_Unity.exe pid=29632` 启动（第 2637 行），此时 `pid=2428` 尚未退出（`10:24:11.389` 才退出，第 2642 行），且 `10_64\version.dll` 处于 `.ver.dat` 隐藏状态，直到 `10:24:12` 才补回（第 2465 行），导致 `pid=29632` 未加载代理。
   - `10:29:51` ~ `10:29:59` 再次启动 `MicroClient.exe`（`pid=4396`、`7528`），旧微端 `pid=17468` 于 `10:29:59.309` 崩溃退出（第 2816–2823 行）。

---

## 3. 结合最新仓库源码定位的 `1.2.0` 全部问题与根因

### 问题 1（阻塞/架构脱节）：代理 DLL 迁移至 `hid.dll` 仅改了诊断，构建与部署层完全未迁移
- **现象**：`1.2.0.exe` 实际打包并部署的仍是 `version.dll`，导致 `toolbox/diagnostics.py` 将其自身部署的代理标记为 `hid.dll=missing` 与 `LEGACY_VERSION_RESIDUAL`（`SSJJ诊断-20261127-102959.txt:11,15-38,215-223`）。
- **根因**：
  - `toolbox/diagnostics.py:276-279,336-367` 已更新为优先检测 `hid.dll` 并将 `version.dll`/`.ver*.dat` 判定为历史残留。
  - 但代理核心代码全部停留在 `1.1.x`：
    - `risk/proxy/__init__.py:42,150`：`NAME = "version.dll"`、`RENAMED = ".ver.dat"`。
    - `risk/proxy/build_proxy.py:23,85-93`：`DEFAULT_OUT = HERE / "version.dll"`，仅导出 17 个 `version.dll` 符号，未导出 `hid.dll` 44 个转发符号。
    - `risk/proxy/version_proxy.c:2,12,200,276`：仍转发与伪装 `C:\Windows\System32\version.dll`。
    - `build_exe.py:57`：仍仅 `--add-data` 打包 `risk\proxy\version.dll`。
    - `risk/guard.py:30,513,602,649-678`：仍只按 `version.dll` / `.ver*.dat` 检查与隐藏。

### 问题 2（高危回归）：`Loader.cs` 移除了 `450ms` 延迟后未在 `StartPatchRetry` 中重试 `ExitGuard.Install()`，导致退出还原彻底失效并引发 `npggNT64.des_unloaded` 崩溃
- **现象**：对比 `1.1.10`（`SSJJ诊断-20261127-003653.txt:1849-1850` 成功挂上 `wantsToQuit` 与 `quitting`），`1.2.0` 中 `ExitGuard.Install()` 全部失败（`SSJJ诊断-20261127-102959.txt:2397-2399`），退出时未调用 `RestoreEverything()`，最终 `SSJJ_BattleClient_Unity.exe`（`pid=2428`）在 `npggNT64.des_unloaded+0xfb3f` 发生 `0xc0000005` 崩溃（`SSJJ诊断-20261127-102959.txt:142-185`）。
- **根因**：
  - 提交 `1f7b768` 移除了 `450ms` post-`root_domain` sleep 后，`Loader.Load()`（`risk/payload/Loader.cs:224-228`）执行时 `UnityEngine.CoreModule` 和主窗口尚未就绪，导致 `ExitGuard.Install()` 首次必定失败。
  - `StartPatchRetry()`（`risk/payload/Loader.cs:282-322`）只重试 `_guardPatched` 与 `_acePatched`，**漏掉了 `ExitGuard.Install()` 的重试**。
  - 叠加本机 `risk_ace_full.txt` 处于 `teardown` 模式（`SSJJ诊断-20261127-102959.txt:2423`，`Loader.cs:511-515` 已注释指出 `teardown` 会拦截 `AceClientManager.Exit/Close` 导致 `npggNT64.des_unloaded` 崩溃），共同导致退出崩溃。

### 问题 3（高危回归）：`quick_login.py` 改用带 URL 参数直启 `MicroClient.exe`，触发 `localtest` 模式及崩溃/挂死
- **现象**：`MicroClient64\debug.log:235` 明确记录 `started with platform localtest, args: https://my.4399.com/yxssjj/wd`，会话末尾 `MicroClient.exe`（`pid=17468`）发生 `AppHangB1` 与 `APPCRASH 0xc0000005`（`SSJJ诊断-20261127-102959.txt:52-140,235,2366`）。
- **根因**：
  - `toolbox/quick_login.py:385-417` 在 `1.2.0` 中将 `launch_official()` 默认启动目标从无参数 `WDlauncher.exe` 改为 `MicroClient.exe https://my.4399.com/yxssjj/wd`，违背了原函数注释“避免触发 MicroClient 的 localtest 模式导致进局后大厅卡死”的约束。

### 问题 4（新功能阻断）：`build_exe.py` 仍排除 `UnityPy`，导致 `1.2.0.exe` 无法使用第三方 Mod 贴图导出/打包
- **现象**：`plan.md:10` 要求 `1.2.0` 支持一键导出原枪 UV 贴图（PNG）与导入 `texture_pack`。
- **根因**：
  - `toolbox/custom_mods.py:228,575` 在 `export_weapon_textures()` 与 `_build_texture_pack_bundle()` 中均直接 `import UnityPy`。
  - 但 `build_exe.py:62` 仍保留 `"--exclude-module", "UnityPy"`，使得打包产物 `生死狙击工具箱-1.2.0.exe` 缺少 `UnityPy`，相关功能在发行版运行时必报 `ModuleNotFoundError`。

### 问题 5（配置持久化缺陷）：`oneclick.py` 与 `backend.py` 接口名/签名不匹配，切换开关会擦除 `self_only` / `killfeed_sim`
- **根因**：
  - `toolbox/ui/pages/oneclick.py:966-980` 查找 `backend.skin_set_option` / `backend.skin_option`，但 `toolbox/backend.py:1172` 定义的是 `skin_set_options(self_only=None, killfeed_sim=None)`。
  - 因此 `oneclick.py` 必定走入 `else` 分支调用 `skin_swap.save_rules(data, allow_empty=True)`；而 `toolbox/skin_swap.py:227` 的 `save_rules()` 只写出 `{"enabled": ..., "rules": ...}`，会直接丢弃 `skin_swap.json` 中的 `self_only` 和 `killfeed_sim` 字段。
  - 另：`toolbox/ui/pages/oneclick.py:1152` 查找 `custom_mod_set_enabled` / `custom_mods_set_enabled` / `set_custom_mod_enabled`，而 `toolbox/backend.py:1217` 导出的是 `custom_mods_toggle(mod_id, enabled)`，存在命名不一致（仅靠 `else` 兜底直调 `custom_mods.set_mod_enabled` 绕过）。

### 问题 6（并发边界）：旧战斗端未退出时新开第二局无法加载代理
- **现象**：`pid=29632` 于 `10:24:02.609` 启动时，同目录 `pid=2428` 直到 `10:24:11.389` 才退出，守护在 `10:24:12` 才补回 `version.dll`（`SSJJ诊断-20261127-102959.txt:2465,2637,2642`），导致 `pid=29632` 启动瞬间目录下无代理文件而漏加载。

---

## 4. 单元测试基线
- 在 `d:\Ccode\ssjjmeihua\ssjj-tool` 执行 `python -m unittest discover -s tests`：`Ran 28 tests in 0.466s - OK`（注：当前测试集未覆盖 PyInstaller 打包后 `UnityPy` 导入、真实战斗端 `ExitGuard` 重试、及 `oneclick.py` 与 `backend.py` 的选项接口一致性）。
