# 风险模式 / 代理 DLL / C# 载荷链路诊断排查报告

- **排查范围**：只读核查 `plan.md`、`agent.md`、两份实机诊断报告（`d:\Desktop\SSJJ诊断-20261127-003653.txt`、`d:\Desktop\SSJJ诊断-20261127-102959.txt`）及 `ssjj-tool/risk/`、`ssjj-tool/build_exe.py`、`ssjj-tool/toolbox/diagnostics.py` 相关源码。
- **对比基线**：
  - 报告 A（`003653`）：`生死狙击工具箱-1.1.10.exe`（`d:\Desktop\SSJJ诊断-20261127-003653.txt:7`）
  - 报告 B（`102959`）：`生死狙击工具箱-1.2.0.exe`（`d:\Desktop\SSJJ诊断-20261127-102959.txt:7`）

---

## 一、核心根因总览

| 序号 | 现象 / 异常 | 严重度 | 核心根因 |
| --- | --- | --- | --- |
| 1 | `v1.2.0.exe` 仍投放 `version.dll`，`hid.dll` 全程缺失，诊断全区报 `LEGACY_VERSION_RESIDUAL` | **高（功能偏离计划）** | `plan.md:7` 与 `diagnostics.py` / `tests` 已按 `hid.dll` 验收，但 `risk/proxy/`（`__init__.py`、`build_proxy.py`、`version_proxy.c`）、`risk/guard.py` 与 `build_exe.py` **完全未迁移**，仍构建并部署 `version.dll` |
| 2 | `003653`（`1.1.10`）战斗端连续在 `npggNT64.des+0x22a04f` 报 `0x80000004` (`STATUS_SINGLE_STEP`) 崩溃 | **高（直接闪退）** | `npggNT64.des` 已加载时，`version_proxy.c` 在 `DllMain` 摘链后 `CreateThread` 起线程 + `Loader.cs` 建后台线程/写 JIT 匿名 RX 页与 12 字节 inline detour，触发 GameGuard 线程/代码完整性拦截 |
| 3 | `102959`（`1.2.0`）战斗端对局结束退出时在 `npggNT64.des_unloaded` 报 `0xc0000005` (BEX64) 崩溃 | **高（退出崩溃）** | 双重叠加：① 本机 `%LOCALAPPDATA%\ssjj-toolbox\risk_ace_full.txt` 残留 `teardown`，覆盖了 `Loader.cs:509-529` 的默认 `none`，patch 了 `AceClientManager.Exit/Close` 导致 GameGuard 卸载崩溃；② `ExitGuard.Install()` 早注入时因 `UnityEngine` 未加载而挂接失败，且 `StartPatchRetry()` 不重试 `ExitGuard`，导致退出前未还原 Hook |
| 4 | `102959` 末尾 `MicroClient.exe` `AppHangB1` + `0xc0000005` 崩溃 | **低（外围无关）** | 发生于 `MicroClient64\MicroClient.exe`（未部署代理 DLL），属游戏微端自身关闭异常，与代理/载荷链路无直接关联 |

---

## 二、逐项证据与源码对照

### 1. 代理 DLL 迁移至 `hid.dll` 未落地（代码与计划/诊断脱节）

- **计划与诊断期待**：
  - `d:\Ccode\ssjjmeihua\plan.md:7` 明确将“代理 DLL 迁移至 `hid.dll`（44 个转发导出...）”列为 v1.2.0 核心升级第 1 项，且 `plan.md:20-22` 标记为已完成 `[x]`。
  - `d:\Ccode\ssjjmeihua\ssjj-tool\toolbox\diagnostics.py:276,336-365,407,460,809-842` 已切换为优先探测 `hid.dll` 并将仅有 `version.dll` 标记为 `LEGACY_VERSION_RESIDUAL`。
- **实机诊断证据（`102959`，运行 `1.2.0.exe`）**：
  - `d:\Desktop\SSJJ诊断-20261127-102959.txt:11`：`proxy_source=...\Temp\_MEI182122\risk\proxy\version.dll size=103936 md5=cc18d561b5d07b0e0c1544e013185057`
  - `d:\Desktop\SSJJ诊断-20261127-102959.txt:15-38`：8 个 `battle\*_64` 目录全部显示 `status=ARMED|LEGACY_VERSION_RESIDUAL exe=present hid.dll=missing hid_dat=none hid_bak=none version.dll=present(match=True)`
  - `d:\Desktop\SSJJ诊断-20261127-102959.txt:44-51`：`proxy_state.entry` 全部为 `has_hid=False has_hid_alt=False has_dll=True`
  - `d:\Desktop\SSJJ诊断-20261127-102959.txt:216-223`：属性探针确认 `hid.dll(missing) | version.dll(size=103936 ...)`
- **源码核查**：
  - `d:\Ccode\ssjjmeihua\ssjj-tool\risk\proxy\__init__.py:42,150`：仍定义 `NAME = "version.dll"`、`RENAMED = ".ver.dat"`，部署/自愈/隐藏/卸载均针对 `version.dll`。
  - `d:\Ccode\ssjjmeihua\ssjj-tool\risk\proxy\build_proxy.py:23,85-94`：仍输出 `version.dll` 并仅导出 `version.dll` 的 17 个符号（`/export:VerQueryValueW` 等）。
  - `d:\Ccode\ssjjmeihua\ssjj-tool\risk\proxy\version_proxy.c:276,305-404,411-474`：转发目标仍为 `C:\Windows\System32\version.dll`，自隐仍改名为 `.ver.dat`。
  - `d:\Ccode\ssjjmeihua\ssjj-tool\build_exe.py:57`：打包数据仍为 `risk/proxy/version.dll`。
  - `d:\Ccode\ssjjmeihua\ssjj-tool\risk\guard.py:513,602,651,678`：探针与日志仍围绕 `version.dll` / `.ver*.dat`。
  - 注：`SSJJ诊断-20261127-102959.txt:193` 显示目标系统 `KnownDLLs: count=32 has_hid=False has_version=False`，`AppCompatFlags\Layers` 无战斗端记录（`:195-197`），环境条件本身支持 `hid.dll` 迁移。

---

### 2. `003653`（`1.1.10.exe`）战斗端 `npggNT64.des+0x22a04f` (`0x80000004`) 崩溃链路

- **诊断证据**：
  - `d:\Desktop\SSJJ诊断-20261127-003653.txt:52-139`：战斗端 `SSJJ_BattleClient_Unity.exe` 在 `00:35:52` 与 `00:36:38` 两次 `APPCRASH`，异常模块均为 `npggNT64.des`，异常代码 `0x80000004`（`STATUS_SINGLE_STEP`），偏移 `0x000000000022a04f`。
  - 对比同次会话中 5 个战斗端进程的存活与模块状态：
    1. `pid=35368`（`00:34:36`）、`pid=5844`（`00:34:50`）：启动探针显示 `non_sys_modules(3)` 不含 `npggNT64.des`（`003653:2208,2220`），`risk_inject.log` 记录 `npgg=未加载`（`003653:1828`），载荷抢先完成初始化并正常运行。
    2. `pid=36032`（`00:36:37`）：启动探针已捕获到 `npggNT64.des` 在 `non_sys_modules(4)` 中（`003653:2232`）；`proxy.log`（`003653:1814-1821`）在 `[proxy] 调用 SsjjRisk.Loader.Load()` 后截断，**无 `Loader.Load 返回`，且 `risk_inject.log` 无该 pid 记录**，进程于 `00:36:38` 被 `npggNT64.des+0x22a04f` 击杀。
- **源码对照与说明**：
  - `version_proxy.c:757-781`：在 `DllMain` 期间执行 `spoof_names` 与 `cloak_module((HMODULE)mod, 0)`（摘除 `InLoadOrder`/`InMemoryOrder` 链），随后立即 `CreateThread(..., worker, ...)`。
  - 当 `npggNT64.des` 已先于注入动作加载时：已摘链模块内发起的 `CreateThread`、`Loader.Load()` 内新建托管线程（`Loader.cs:285`、`WeaponSwapper.cs:146`、`KillFeedSimulator.cs:83`）以及 `DynamicMethod` 分配的匿名可执行页 + 12 字节 `48 B8 <addr> FF E0` inline detour（`WeaponSwapper.cs` / `KillFeedSimulator.cs:179-190`）会直接命中 GameGuard 的反调试/内存与线程校验并触发 `0x80000004`。
  - 附注：`risk_mode.log`（`003653:2198,2205,2211,2217,2223,2229` 及 `102959:2460`）中 `[proxy-probe]` 均打印 `version=C:\Windows\System32\version.dll @0x7FF9A9400000 (40960B)`，这是因为 `DllMain` 已把自身 LDR 路径伪装为系统 `version.dll`（`version_proxy.c:757`），探针读到的是伪装后的模块名，并非代理未加载（`proxy.log` 与 `risk_inject.log` 均证实代理已执行）。

---

### 3. `102959`（`1.2.0.exe`）战斗端退出时 `npggNT64.des_unloaded` (`0xc0000005`) 崩溃链路

- **诊断证据**：
  - `d:\Desktop\SSJJ诊断-20261127-102959.txt:142-185`：`10:24:02` `SSJJ_BattleClient_Unity.exe`（`pid=2428` / `0x97c`）发生 `BEX64` 崩溃，模块 `npggNT64.des_unloaded`，偏移 `0x000000000000fb3f`，异常代码 `0xc0000005`；`session-*.log`（`102959:2642`）记录 `pid=2428` 退出前存活约 2 分 22 秒（`10:21:49` -> `10:24:11`）。
  - `d:\Desktop\SSJJ诊断-20261127-102959.txt:2388-2443`（`risk_inject.log`）：
    - 首次进入 `Loader.Load()`（`10:21:49.417`）：
      - `RuntimeCheatGuard` 未找到，`KillGuard` 返回 `False`（`:2391-2394`）
      - `AceClientManager` 未找到，`DowngradeAce` 返回 `False`（`:2395-2396`）
      - `ExitGuard.Install()` 全部失败：`wantsToQuit` 挂不上、`quitting` 挂不上、`WndProc` 已挂 `0` 个窗口（`:2397-2399`）
    - 约 250ms 后 `StartPatchRetry()` 第 2 次重试（`10:21:49.664-677`）：
      - 命中 `RuntimeCheatGuard` 并 patch 9 处（`:2405-2416`）
      - 命中 `AceClientManager`，**执行了 `ACE 策略=teardown`**，patch 了 `Exit`、`eixt_ace`、`user_loginOff_ace`、`Close` 4 个方法（`:2418-2424`）
    - 随后 `KillFeedSimulator` 安装 1 处 12 字节 detour（`:2426`），`WeaponSwapper` 安装 8 处 12 字节 detour（`:2427-2442`）。
- **源码根因（两处叠加）**：
  1. **本机 `risk_ace_full.txt` 残留 `teardown` 触发已知卸载崩溃**：
     - `d:\Ccode\ssjjmeihua\ssjj-tool\risk\payload\Loader.cs:509-529` 注释已明确记录：`teardown` 会打掉 `AceClientManager.Exit/Close`，导致 nProtect 无法正常收尾，在“对局结束 → 进程退出”时崩在 `npggNT64.des_unloaded + 0xc0000005`，因此代码默认策略已于 2026-11-25 改为 `none`。但 `AceMode()` 会优先读取 `%LOCALAPPDATA%\ssjj-toolbox\risk_ace_full.txt`，实机该文件内仍为 `teardown`，导致再次命中同一崩溃。
  2. **`ExitGuard.Install()` 早注入时机失效且永不重试**：
     - `d:\Ccode\ssjjmeihua\ssjj-tool\risk\payload\ExitGuard.cs:87-121`：`Install()` 首次被调用时无论 `HookWantsToQuit()` / `HookQuitting()` / `HookWindows()` 是否成功，都会直接置 `_installed = true`。
     - `d:\Ccode\ssjjmeihua\ssjj-tool\risk\payload\Loader.cs:224-228,282-322`：`ExitGuard.Install()` 仅在 `Load()` 初期调用一次（此时 `UnityEngine` 尚未加载且无主窗口），而 `StartPatchRetry()` 只重试 `KillGuard()` 与 `DowngradeAce()`，**从不重试 `ExitGuard.Install()`**。
     - 结果：全局限定的 9 处 12 字节 `48 B8 <addr> FF E0` inline detour 与 13 处 `ret`/`xor eax,eax; ret` 字节补丁在退出时无法通过 `Application.wantsToQuit` / `Application.quitting` / `WndProc` 提前还原，进一步恶化退出阶段代码段校验与卸载稳定性。

---

### 4. 外围异常排除（`MicroClient.exe` 崩溃）

- `d:\Desktop\SSJJ诊断-20261127-102959.txt:52-140`：`10:29:55` `MicroClient.exe`（`pid=17468`）发生 `AppHangB1` 与 `0xc0000005`（`MicroClient.exe+0x6c4b9`），对应会话末尾微端退出时间点（`102959:2816-2823`）。
- 代理 DLL 仅投放于 `battle\*_64` 目录，不涉及 `MicroClient64\`，故此崩溃与代理 DLL / C# 载荷链路无直接关系。

---

## 三、后续修复建议方向（供主控决策）

1. **完成 `hid.dll` 迁移**：将 `risk/proxy/version_proxy.c`、`build_proxy.py`、`risk/proxy/__init__.py`、`risk/guard.py`、`build_exe.py` 真正迁移至 `hid.dll`（44 个转发导出，`.hid.dat` 或对应自隐策略，并清理旧 `version.dll` 残留），使代码与 `plan.md`、`diagnostics.py` 及单测一致。
2. **修复 `ExitGuard` 重试机制**：在 `Loader.StartPatchRetry()` 中补充 `ExitGuard` 延迟重试（待 `UnityEngine.Application` 就绪且窗口创建后再挂载 `wantsToQuit` / `quitting` / `WndProc`），确保退出前 `Loader.RestoreEverything()` 必能触发。
3. **强制/清理 `ACE` 策略**：清理或忽略旧版 `risk_ace_full.txt` 中的 `teardown`（或显式迁移为 `none`），避免继续拦截 `AceClientManager.Exit/Close` 引发 `npggNT64.des_unloaded` `0xc0000005` 崩溃。
