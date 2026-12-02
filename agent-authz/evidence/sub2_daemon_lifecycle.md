# 子代理 2 证据报告：工具箱守护进程、代理部署与清理生命周期分析

- **分析对象**：`d:\Ccode\ssjjmeihua\ssjj-tool`（`risk\proxy\__init__.py`、`risk\guard.py`、`risk\config.py`、`risk\injector.py`、`risk\proxy\version_proxy.c`、`toolbox\backend.py`、`toolbox\oneclick.py`、`toolbox\ssjj_toolbox.py`、`toolbox\ui\main_window.py`、`toolbox\ui\pages\oneclick.py`、`toolbox\ui\pages\risk.py`、`toolbox\ui\pages\home.py`、`ssjj_paths.py`、`local_cdn.py`、`build_exe.py`）
- **本机对照基线**（只读核查）：
  - `d:\Ccode\ssjjmeihua\ssjj-tool\risk\proxy\version.dll`：87,552 字节，MD5 `54ba3258d23fb59eebb47788484a76f2`（mtime `2026-11-25 20:04:53`）
  - 本机游戏目录 `C:\Program Files (x86)\Wooduan\SSJJ-4399\battle\` 下存在 8 个区服子目录（`2_64`、`5_64`、`8_64`、`9_64`、`10_64`、`11_64`、`12_64`、`16_64`），均部署有 `version.dll`（87,552 字节，MD5 同上）及 `version.dll.bak-20261125-130049`（61,440 字节）。
  - `%LOCALAPPDATA%\ssjj-toolbox\proxy_state.json` 仍记录 `13:00:49` 的旧哈希 `9242db1d708e0fb64be06732bc3b3809`（证实后续 20:05:50 更新到 87,552 B 是通过 `heal()` 而非 `install()` 完成）。
  - 诊断样本（来自主控对话输入）：Win11 Build 26200，路径 `D:\傻傻积极\SSJJ-4399\battle\{3_64, 18_64, 21_64}`；20:45:19 `18_64`（PID 4060）正常进图并在 20:45:20 出现「补回 1 个」；20:48:46 `3_64`（PID 8112）`proxy.log` 无输出且无「补回 1 个」，20:48:48.428 `RuntimeCheatGuard` 报错并 2 秒后退出。

---

## 问题 1：工具箱如何向 `battle\*_64\` 部署 `version.dll`？如何处理多个区服目录？

### 1.1 结论摘要（已证实）
1. **无差别全区服枚举**：工具箱通过 `risk/proxy/__init__.py:79-93` 的 `battle_dirs()` 枚举 `GAME_DIR\battle\` 下**所有**包含 `SSJJ_BattleClient_Unity.exe` 的子目录，不区分当前登录大区、也不区分是否启用。
2. **多条触发链路默认全量部署**：无论是点击「部署代理」、点「一键启动」、点「只开注入守护」，还是工具箱启动 300ms 后自动恢复（`restore_on_startup()`），最终都会进入 `proxy.install(all_dirs=True)` 或 `proxy.heal()`，将 `version.dll` **一次性铺满所有 `battle\*_64\` 目录**（例如同时写入 `3_64`、`18_64`、`21_64`）。
3. **默认配置即自动触发**：`risk/config.py:20-34` 默认 `enabled=False` 但 `inject.enabled=True`、`inject.method="proxy"`（仓库 `ssjj-tool/risk_config.json:2,10-12` 亦同）。只要 `inject.enabled` 未被显式设为 `False`，工具箱每次启动都会自动准备/补齐所有区服目录下的 `version.dll`。

### 1.2 精确代码路径与逻辑
- **游戏根目录探测 (`ssjj_paths.py:54-171`)**：`_detect_game_dir()` 按默认路径 -> 注册表协议 `wd.ssjj.4399` / 卸载表 -> 桌面 `.lnk` -> 常见盘符探测 `GAME_DIR`。
- **多区服目录枚举 (`risk/proxy/__init__.py:79-93`)**：
  ```python
  for n in sorted(os.listdir(base)):
      d = os.path.join(base, n)
      if os.path.isfile(os.path.join(d, "SSJJ_BattleClient_Unity.exe")):
          out.append(d)
  ```
  只要某区服曾初始化过战斗端文件，其目录就会永久留在 `battle_dirs()` 返回列表中。
- **代理 DLL 来源 (`risk/proxy/__init__.py:66-76`, `build_exe.py:57`)**：`dll_source()` 优先取 PyInstaller 解包目录 `_MEIPASS\risk\proxy\version.dll`，源码模式下取 `risk\proxy\version.dll`。
- **四条部署入口**：
  1. **手动按钮「部署代理」**：`toolbox/ui/pages/oneclick.py:229,308,667-684` -> `toolbox/backend.py:878-880` (`risk_proxy_install(all_dirs=True)`) -> `risk/proxy/__init__.py:232-294` `install()`。
  2. **「一键启动」/「首页直登」**：
     - `toolbox/ui/pages/oneclick.py:294,927` -> `toolbox/oneclick.py:191-198` (`method == "proxy"` 时调用 `guard.inject_start()`)。
     - `toolbox/ui/pages/home.py:225,449` -> `toolbox/backend.py:1097-1105` (`quick_login_launch()` 调用 `risk_inject_start()` -> `guard.inject_start()`)。
  3. **「开启注入守护 / 风险模式」**：`toolbox/ui/pages/oneclick.py:274,305,702-716` / `toolbox/ui/pages/risk.py:111,187,384-400` -> `risk/guard.py:436-472` `inject_start()`：
     - 第 453 行先调用 `_proxy.heal(emit=log)`；
     - 第 454-456 行若 `installed_count == 0` 再调用 `_proxy.install(emit=log)`；
     - 第 462-463 行启动守护线程 `_ensure_thread()`。
  4. **工具箱启动自动恢复（隐式部署）**：`toolbox/ui/main_window.py:290,326-340` 启动 300ms 后调用 `backend.restore_on_startup()` (`toolbox/backend.py:1193-1226`)。当 `risk_config.json` 中 `enabled=False` 且 `inject.enabled=True` 时，第 1220-1223 行自动调用 `guard.inject_start()`，从而触发 `heal()` / `install()`。
- **多目录部署行为细节 (`risk/proxy/__init__.py:232-294`)**：
  - `install(dirs=None, emit=None, all_dirs=True)` 第 238 行：`targets = dirs or battle_dirs()`。虽然第 241-248 行留有 `all_dirs=False` 的单目录分支（查找 `running_battle_dir()` 或退回 `targets[0]`），但**全仓无任何调用方传 `all_dirs=False`**。
  - 遍历每个目录 `d`：
    - 若 `version.dll` 已存在且 MD5 与 `src` 一致：跳过复制，更新 `proxy_state.json` 的 `installed[d]` 为 `skip: True`（`256-260` 行）。
    - 若 `version.dll` 存在但 MD5 不同：先删除旧 `version.dll.bak-*`（`263-267` 行，注释说明避免被自检当成 exe 旁可疑 DLL），把原 `version.dll` 改名为 `.bak-YYYYmmdd-HHMMSS`（`268-269` 行），再 `shutil.copy2(src, dst)`（`272` 行）。
    - 若文件被占用触发 `PermissionError`，记录 `failed` 并跳过（`275-276` 行）。
    - 最后写回 `%LOCALAPPDATA%\ssjj-toolbox\proxy_state.json`（`280-282` 行）。
  - **关键缺陷**：`install()` 不会清理目录里残留的 `.ver.dat` ~ `.ver9.dat`；而 `heal()` 在 `version.dll` 缺失时会直接通过 `shutil.copy2(src, cur)` 把 `version.dll` 复制进任意 `battle_dirs()` 目录（`215-218` 行），**且 `heal()` 从不更新 `proxy_state.json`**。

---

## 问题 2：写入 `risk_mode.log` 和「补回 1 个」的守护逻辑、触发条件、轮询间隔、竞态窗口，及 20:45:20 vs 20:48:46 差异原因

### 2.1 代码位置、轮询间隔与触发条件（已证实）
- **日志定义与写入**：`risk/guard.py:28-29` 定义 `LOG_PATH = %LOCALAPPDATA%\ssjj-toolbox\risk_mode.log`；`risk/guard.py:82-103` `log(text)` 以 `"[%H:%M:%S] %s"` 格式追加写入（超 2MB 截断保留尾部 256KB）。
- **守护线程与轮询间隔**：
  - `risk/guard.py:384-391` `_ensure_thread()` 启动名为 `"ssjj-risk-inject"` 的后台 daemon 线程运行 `_watch()`（`risk/guard.py:247-381`）。
  - 另：`local_cdn.py:1709-1713` 在 `--accel-daemon` 模式下若 `guard.status().get("enabled")` 为 True，也会启动 `_ensure_thread()`。
  - 轮询间隔：`POLL_INTERVAL = 1.5` 秒（`risk/guard.py:26`），代理模式分支每轮末尾执行 `_stop.wait(POLL_INTERVAL)`（`risk/guard.py:286`）。
- **「补回 1 个」逻辑与触发条件 (`risk/guard.py:260-287`, `risk/proxy/__init__.py:163-229`)**：
  1. `_watch()` 在第 250 行启动线程时**仅读取一次** `mode = str(config.get("inject.method") or "proxy").lower()`，之后循环中要求 `config.get("inject.enabled")` 为 True（`261` 行）且 `mode == "proxy"`（`265` 行）。
  2. 第 268-273 行遍历 `injector.list_processes("SSJJ_BattleClient_Unity.exe")`（`risk/injector.py:261-284` 过滤出线程数 `> 0` 的进程）：只要发现新 PID，**不校验 `proxy.log` 或模块是否实际加载**，直接加入 `_done_pids` 并写入 `[proxy] pid=%d 战斗端已启动，载荷由 version.dll 代理加载（不做跨进程注入）`。
  3. 第 278-285 行（**关键逻辑**）：
     ```python
     dirs = _proxy.battle_dirs()
     if dirs and len(_proxy.deployed()) < len(dirs):
         ok, msg = _proxy.heal()
         if ok and "补回 0 个" not in msg and "补回" in msg:
             log("[proxy] " + msg)
     ```
     - **触发条件**：`battle_dirs()` 非空，且 `len(_proxy.deployed()) < len(dirs)`。
     - `deployed()` (`risk/proxy/__init__.py:109-121`) 仅统计同时满足“存在 `version.dll`”且“其 MD5 等于当前 `our_md5()`”的目录数量。
     - 值得注意的是，`risk/guard.py:276-277` 注释明确写明：**“不再等‘一个战斗端都没有’——僵尸进程会让 ps 永远非空，第二局就失效”**。即**守护线程在战斗端仍在启动或运行期间也会立即补回 `version.dll`**，完全不等待战斗端退出或自检完成。
  4. `heal()` 内部行为 (`risk/proxy/__init__.py:176-229`)：
     - 若某目录 `d` 缺少 `version.dll`：先遍历 `_alts(d)`（`.ver.dat`, `.ver1.dat`..`.ver9.dat`），MD5 不符则删掉（`stale += 1`），MD5 匹配则尝试 `os.replace(a, cur)` 把 `.ver*.dat` 搬回 `version.dll`（`209-212` 行）。若 `os.replace` 抛异常或无可用 `.ver*.dat`（`not moved`），第 215-218 行直接 **`shutil.copy2(src, cur)` 拷贝一份全新的 `version.dll`**。两种方式都会令 `fixed += 1`。
     - 第 222 行生成 `"代理文件：正常 %d 个、补回 %d 个" % (kept, fixed)`。只有当 `fixed > 0`（消息不含 `"补回 0 个"`）时，`guard.py:282-283` 才会在 `risk_mode.log` 输出 `[proxy] 代理文件：正常 X 个、补回 Y 个`。
     - *(注：在 `guard.inject_start()` 第 453 行传了 `emit=log`，当 `fixed > 0` 时第 227-228 行也会直接写一条不带 `[proxy]` 前缀的 `代理文件：正常 X 个、补回 Y 个` 到 `risk_mode.log`。)*

### 2.2 竞态窗口分析（已证实）
代理侧（`risk/proxy/version_proxy.c`）与守护侧（`risk/guard.py` + `risk/proxy/__init__.py`）之间存在严重的**双端异步竞态**：
1. **代理侧时间线 (`risk/proxy/version_proxy.c:497-513, 558-599`)**：
   - `SSJJ_BattleClient_Unity.exe` 加载 `version.dll` 时，`DllMain(DLL_PROCESS_ATTACH)` 在加载器锁内只做 `spoof_names`、`cloak_module(..., 0)` 并设置 `SetTimer(0, 1, 25, on_timer)`（不能在 `DllMain` 内改名，因为镜像句柄无 share-delete）。
   - 约 25ms 后主线程进入消息循环触发 `on_timer` 第 1 拍，调用 `hide_self()` (`version_proxy.c:384-426`) 用 `MoveFileExW(..., 0x8)` 把 `version.dll` 改名为 `.ver.dat`（占不到则试 `.ver1.dat`..`.ver9.dat`），失败则每 25ms 重试最多 80 次（2 秒）。
2. **竞态窗口（[自改名完成 T_rename, RuntimeCheatGuard 目录扫描结束 T_scan]）**：
   - 正常情况下，代理在进程启动后约 25ms+（或主线程首次派发 `WM_TIMER` 时）完成自改名，目录中 `version.dll` 消失；随后游戏自带 `RuntimeCheatGuard` 扫描 `exe` 同级目录（已知历史记录中早则 ~90ms，诊断日志 `3_64` 中出现在启动约 1.5s 后的 `20:48:48.428`）。
   - **冲突根源**：工具箱守护线程 `_watch()` 以 **`POLL_INTERVAL = 1.5s`** 盲目轮询，且**完全不判断 `SSJJ_BattleClient_Unity.exe` 是否刚启动或仍在运行**。
   - **本机实证**：在 `C:\Program Files (x86)\Wooduan\SSJJ-4399\battle\5_64\` 下，20:56:01 `proxy.log` 记录 `已把自身文件改名为 .ver.dat`；仅 2 秒后、战斗端仍在对局中（`battle\5_64\log\debug.log` 至 `20:56:12.893` 才退出），`risk_mode.log` 已在 `[20:56:03]` 记录 `[proxy] 代理文件：正常 7 个、补回 1 个`，且 `battle\5_64\` 目录里 `.ver.dat` 已变回 `version.dll`（`os.replace` 在进程运行期间即可把映射中的 `.ver.dat` 改回原名，即便改名失败也会被 `shutil.copy2` 强行新写一份 `version.dll`）。
   - **后果**：只要 `_watch()` 的 1.5 秒节拍恰好落在 **`T_rename` 之后、`T_scan` 之前**，守护就会“主动把刚刚躲起来的 `version.dll` 放回游戏目录”，直接撞上 `RuntimeCheatGuard` 的目录扫描！

### 2.3 为什么 20:45:20（`18_64`）出现了「补回 1 个」，而 20:48:46（`3_64`）没有出现？
- **20:45:20（`18_64`，PID 4060）出现「补回 1 个」的原因（已证实逻辑链）**：
  1. `18_64` 启动时成功加载了 `battle\18_64\version.dll` 并触发 `on_timer` -> `hide_self()`，将 `battle\18_64\version.dll` 改名为 `.ver.dat`；
  2. 当 `RuntimeCheatGuard` 在约 20:45:19 执行目录扫描时，`battle\18_64\` 内不存在 `version.dll`，因此通过检查顺利进图；
  3. 约 1~2 秒后的下一次 1.5s 轮询（`20:45:20`），`_watch()` 发现 `len(_proxy.deployed())` 从 3 变为 2（少了 `18_64`），于是调用 `_proxy.heal()` 将 `version.dll` 补回 `18_64`，在 `risk_mode.log` 写下 `代理文件：正常 2 个、补回 1 个`（此时已晚于 `RuntimeCheatGuard` 的扫描时机）。
- **20:48:46（`3_64`，PID 8112）没有出现「补回 1 个」的原因（已证实守护侧因果）**：
  1. 诊断日志明确记录 `3_64` 该次启动 **`proxy.log` 一行都没写出**，且到 `20:48:48.428` 仍存在 `D:\傻傻积极\SSJJ-4399\battle\3_64\version.dll`（87,552 B，哈希与其他区一致）。
  2. 说明在 20:48:46 ~ 20:48:50 战斗端存活的 ~4 秒窗口内，`battle\3_64\version.dll` **从未被重命名为 `.ver*.dat` 或从目录消失**（代理的 `on_timer`/`hide_self()` 未执行或改名前即失效，具体 DLL 未写入 `proxy.log` 的底层原因归子代理 1 定界）。
  3. 因此在 `_watch()` 20:48:46 ~ 20:48:50 期间执行的 2~3 次 1.5s 轮询中，`_proxy.deployed()` 在 `3_64`、`18_64`、`21_64` 三个目录里都能检出 MD5 正确的 `version.dll`，`len(_proxy.deployed()) == len(dirs) == 3`。
  4. **`len(_proxy.deployed()) < len(dirs)` 不成立**，`_watch()` 根本不会调用 `_proxy.heal()`（即便调用也会因 `fixed == 0` 被 `guard.py:282` 的 `"补回 0 个" not in msg` 过滤），所以 `risk_mode.log` 不会出现「补回 1 个」。
  5. **结论归属**：`risk_mode.log` 没有出现「补回 1 个」是 **`3_64` 代理未发生自改名的必然观测结果**，而不是导致 `3_64` 过检测失效的原因；相反，守护进程在第 270-272 行仍看到 PID 8112 就记录 `战斗端已启动，载荷由 version.dll 代理加载`，掩盖了代理实际未执行的事实。

---

## 问题 3：为什么关闭工具箱不会删除 `version.dll` 和 `.ver*.dat`？「移除代理」按钮具体做了什么清理？

### 3.1 为什么关闭工具箱（右上角退出 / 异常退出）不会删除残留文件？（已证实）
1. **右上角点击「关闭」的正常退出链**：
   - `toolbox/ui/main_window.py:129` 标题栏关闭按钮连接到 `self._win.close` -> 触发 `MainWindow.closeEvent()` (`toolbox/ui/main_window.py:422-476`)。
   - `closeEvent()` 隐藏窗口并在后台线程执行 `backend.shutdown_all()` (`toolbox/backend.py:786-829`)，完成后通知 `_poll_shutdown()` (`478-492` 行) 调用 `app.quit()`。
   - `shutdown_all()` (`toolbox/backend.py:807-828`) 仅依次执行：
     1. `risk_inject_stop()` (`risk/guard.py:475-479`)：把 `risk_config.json` 的 `inject.enabled` 改 `False`，设置 `_stop` 停掉 `_watch()` 线程；
     2. `risk_disable()` (`toolbox/backend.py:780-783` -> `risk/guard.py:635-643`)：停线程、把 `risk_config.json` 的 `enabled` 改 `False`、清空内存 `_done_pids`；
     3. `accel_stop()` + `hosts_set(False)` + `_kill_all_accel_daemons()`：停掉本地加速服务并还原 `hosts`。
   - **全程没有任何一步调用 `proxy.uninstall()` 或删除 `battle\*_64\version.dll` / `.ver*.dat`**。
   - `toolbox/ssjj_toolbox.py:59-86` 的 `_install_quit_guard` 只负责等待 `ssjj_shutdown_done` 后执行 `os._exit(0)`，也不做文件清理。
2. **设计动机（源码证据）**：`risk/proxy/__init__.py:24,291` 明确注释`“代理只在战斗端启动时生效，装了之后新开一局即生效，不需要工具箱常开”`，作者刻意把 `version.dll` 设计为**持久化驻留在游戏目录**，从而在关闭工具箱时故意保留 `version.dll`。
3. **异常退出 / 强杀 / 超时强退链**：
   - 若程序崩溃、超时 12s/20s 触发 `os._exit(0)`（`main_window.py:479`、`ssjj_toolbox.py:70-78`）、任务管理器结束进程，或被新启动实例的 `_kill_other_gui_instances()` (`toolbox/ssjj_toolbox.py:175-215`, `Stop-Process -Force`) 强制终止：
     - 连 `shutdown_all()` 都不会运行，不仅 `version.dll` / `.ver*.dat` 原样残留，甚至 `risk_config.json` 中的 `inject.enabled` 也仍保留为 `True`。
4. **启动清理 `startup_housekeeping()` 也不管代理文件 (`toolbox/backend.py:1239-1327`)**：
   - 工具箱启动时（`ssjj_toolbox.py:307-308`）只清理 `hangdumps\*.dmp`、无窗口残留的 `MicroClient.exe` 和 `old_microclient*`，不检查或清理 `battle\*_64\` 下的 `version.dll` / `.ver*.dat`。
5. **旁路退出入口也不清理代理**：
   - 「换肤注入」页的「全部关闭并还原」(`toolbox/ui/pages/risk.py:70,336` -> `backend.risk_disable()`)、两处「停止注入守护」(`risk_inject_stop()`)、「一键启动」页的「全部还原外观 / 清空全部规则」(`oneclick.py:163-168` -> `oneclick.restore()` / `clear_all_rules()`) 均不调用 `proxy.uninstall()`。
   - *(UI 顺带发现：`build_exe.py:133` 的使用说明写“侧栏「换肤注入」→ 点「移除代理」”，但实际 `toolbox/ui/pages/risk.py` 中并没有「移除代理」按钮，该按钮只存在于 `toolbox/ui/pages/oneclick.py:230` 的「⑤ 高级开关」折叠/下方卡片中。)*

### 3.2 「移除代理」按钮具体做了什么清理？（已证实）
- **调用链**：`toolbox/ui/pages/oneclick.py:230,309,686-700` (`_proxy_remove`) -> `toolbox/backend.py:883-892` (`risk_proxy_uninstall`) -> `risk/proxy/__init__.py:297-331` (`proxy.uninstall`)。
- **`backend.risk_proxy_uninstall()` 的前置止血 (`toolbox/backend.py:883-892`)**：
  1. `risk_inject_stop()`：停掉 `_watch()` 线程并把 `risk_config.json` 中 `inject.enabled` 设为 `False`，避免删除后 1.5s 内被 `heal()` 重新补回；
  2. `save_app_setting("risk_enabled", False)` 与 `guard.disable()`：关闭总开关持久化标志，防止下次重启工具箱时 `restore_on_startup()` 再次自动部署。
- **`proxy.uninstall()` 的清理逻辑 (`risk/proxy/__init__.py:297-331`)**：
  1. 收集受控哈希集合 `hashes`（`300-303` 行）：包含当前源 DLL 的 `our_md5()`、`proxy_state.json` 顶层的 `"md5"`，以及 `proxy_state.json["installed"]` 中每个目录记录的历史 `"md5"`。
  2. 遍历 `battle_dirs()` 返回的所有战斗端目录（`305-316` 行）：
     - 待检查文件列表：`[os.path.join(d, "version.dll")] + _alts(d)`，即 `version.dll` 和 `.ver.dat`、`.ver1.dat` ~ `.ver9.dat`。
     - 仅当 `_md5(f) in hashes` 时调用 `os.remove(f)`（`310-314` 行）；若哈希不匹配则跳过保留（`kept.append(f)`）；若占用报错则记录 `failed`。
  3. 仅当 `not failed` 时清空 `state["installed"] = {}` 并写回 `proxy_state.json`（`317-320` 行）。
- **「移除代理」仍存在的清理死角（已证实）**：
  1. **旧版哈希漏删**：若用户删除过 `%LOCALAPPDATA%\ssjj-toolbox\proxy_state.json`、换过打包版本（且旧版曾只靠 `heal()` 部署而未更新 `proxy_state.json`），则目录里旧版 `version.dll` / `.ver*.dat` 的 MD5 不在 `hashes` 中，`uninstall()` 会将其判定为“无法确认属于本工具”并**保留不删**，界面却仍返回成功提示（`"已移除 0 个代理文件；保留 N 个其他文件"`）。
  2. **未清理 `version.dll.bak-*`**：`uninstall()` 只查 `version.dll` 和 `.ver*.dat`，不删 `install()` 第 268 行生成的 `version.dll.bak-YYYYmmdd-HHMMSS`。
  3. **文件占用失败**：若战斗端正在运行或句柄未释放导致 `os.remove(f)` 抛 `OSError`，文件会继续残留，但 `risk_inject_stop()` 已经将守护停掉。

---

## 问题 4：残留 `version.dll`（或 `.ver*.dat`）后，为何出现“貌似无论如何都进不去”？有哪些具体触发路径？

结合工具箱守护逻辑与游戏启动逻辑，单区或多区出现该现象的 **5 条具体触发路径** 如下：

### 路径 A：关闭工具箱 / 异常退出后的“无感知持久化残留”（最常见）
- **链路**：工具箱通过 `install()` / `heal()` / `restore_on_startup()` 在 `battle\*_64\` 写入 `version.dll` -> 用户因进不去或想恢复纯净，点击右上角关闭工具箱（触发 `shutdown_all()`，仅停守护线程，**不删 DLL**）或直接强杀 -> 用户直接从官方启动器 `WDlauncher.exe` / `MicroClient.exe` 重进该区服 -> 战斗端 `SSJJ_BattleClient_Unity.exe` 拉起后，`RuntimeCheatGuard` 扫描同目录残留的 `version.dll` 并在 ~2s 内强退。
- **用户体感**：明明已经关闭了工具箱甚至重启了微端，只要进这个区就必退，看似“无论如何都进不去”。

### 路径 B：工具箱开启下，“`deployed()` 误判正常 + 持续触发失败”的同区死锁
- **链路**：在某一环境/区服目录（如 `3_64`）中，`version.dll` 在启动后未能写入 `proxy.log` 也未能改名为 `.ver.dat` -> 战斗端在 ~1.5s 被 `RuntimeCheatGuard` 击杀，**`version.dll` 仍以原名、原 MD5 留在目录中** -> 守护 `_watch()` 每 1.5s 扫描时发现 `len(_proxy.deployed()) == len(dirs)`，认为该区代理“状态正常”既不修复也不告警，且在第 272 行还记录“载荷由 version.dll 代理加载” -> 下次再进同一区服（`3_64`），100% 重复命中该状态并秒退。
- **为何“换个号就好了”**：不同账号选择不同大区时，官方微端启动的是不同区服目录（例如 18 区用 `battle\18_64\`，3 区用 `battle\3_64\`）。切到另一个之前未写入 `version.dll`、刚更新覆盖过、或在该次启动中自改名成功且 `heal()` 晚于扫描的区服目录时就能正常进入；一旦切回残留且持续失效的区服目录，立刻再次被拦。

### 路径 C：守护 1.5s 轮询与游戏自检窗口撞车（`heal()` 在运行期反向放回 `version.dll`）
- **链路**：战斗端启动 -> 第 25ms `on_timer` 成功将 `version.dll` 改名为 `.ver.dat` -> 此时战斗端尚未完成 `RuntimeCheatGuard` 的目录扫描（~90ms 至 ~1.5s）-> 若守护线程 `_watch()` 的 1.5s 轮询恰好在 **[自改名完成, 目录扫描完成]** 之间触发 -> 因 `guard.py:276-280` **故意不等待战斗端退出**，`len(_proxy.deployed()) < len(dirs)` 立即成立 -> `heal()` 通过 `os.replace(".ver.dat", "version.dll")` 或回退 `shutil.copy2(src, cur)` **把 `version.dll` 当场补回正在启动的目录** -> `RuntimeCheatGuard` 扫描时正撞上刚被守护补回的 `version.dll` 而强退战斗端，并把补回来的 `version.dll` 留在目录中继续阻塞后续启动。

### 路径 D：只靠手动删除 `version.dll` 而不点「移除代理」/ 不改配置导致的“删了又长回来”
- **链路**：
  1. 工具箱开着时：用户手动删掉 `battle\3_64\version.dll` -> 若未在工具箱停止守护，`_watch()` 在 1.5 秒内发现 `deployed()` 少 1 个，立即通过 `heal()`（`os.replace(.ver*.dat)` 或 `shutil.copy2`）把 `version.dll` 重新写回 `3_64`。
  2. 工具箱曾经异常退出/崩溃时：`risk_config.json` 中的 `inject.enabled` 仍为 `True`（`risk/config.py:25` 默认即为 `True`）。用户手动删掉 `version.dll` 后，只要再次打开工具箱（即使什么都不点），`MainWindow.__init__` 300ms 后调用 `backend.restore_on_startup()` (`toolbox/backend.py:1220-1223`) 会自动拉起 `guard.inject_start()` -> `heal()`，**静默把所有区服的 `version.dll` 全部重新铺回去**。
  3. 点「移除代理」时的静默漏删：若目录下残留的是 `proxy_state.json` 未记录的旧版 `version.dll` 或 `.ver*.dat`，`proxy.uninstall()` 因哈希不在 `hashes` 中会跳过保留（`risk/proxy/__init__.py:310-312`），导致表面“移除成功”实则文件仍在。

### 路径 E：多区全量铺设 + `.ver*.dat` 槽位耗尽 / 多守护进程竞争
- **多区扩散**：`install()` 与 `heal()` 无差别向所有 `battle\*_64\` 写入 `version.dll`，导致用户在 A 区开过换肤却污染了 B、C 区目录。
- **`.ver*.dat` 槽位耗尽（`version_proxy.c:405-425`）**：若多次残留被占用的 `.ver.dat` ~ `.ver9.dat`（例如战斗端崩溃留存句柄或安全软件锁文件），且 `heal()` 在 `version.dll` 缺失时尝试 `os.replace` 失败转而 `shutil.copy2` 写新 `version.dll`，目录下同时堆积无法删除的 `.ver*.dat`，一旦 10 个槽位全部被锁，`hide_self()` 返回 `-1999`，`version.dll` 必留原地被拦截。
- **双守护并存**：如果旧版或独立 `--accel-daemon` 在 `risk_config.json` `enabled=True` 时运行（`local_cdn.py:1710-1713`），与 GUI 守护进程或异常未退的旧 GUI 实例并发执行 `_watch()`，会在后台持续向游戏目录补回 `version.dll`。

---

## 事实状态汇总表

| 结论项 | 状态 | 关键依据（`路径:行号`） |
| :--- | :--- | :--- |
| 工具箱默认对所有 `battle\*_64` 全量部署 `version.dll` | **已证实** | `risk/proxy/__init__.py:79-93,238`；`toolbox/backend.py:878-880` |
| 关闭工具箱仅停守护进程与改配置，不删除游戏目录下任何代理文件 | **已证实** | `toolbox/ui/main_window.py:422-453`；`toolbox/backend.py:786-829`；`risk/guard.py:475-479,635-643` |
| `inject.enabled` 默认 True，工具箱重启 300ms 后自动 `heal()`/`install()` | **已证实** | `risk/config.py:25,34`；`toolbox/ui/main_window.py:290`；`toolbox/backend.py:1218-1226`；`risk/guard.py:453-456` |
| 「补回 1 个」由 `_watch()` 每 1.5s 检查 `len(deployed()) < len(dirs)` 触发，且不等待战斗端退出 | **已证实** | `risk/guard.py:26,274-286`；`risk/proxy/__init__.py:109-121,163-229` |
| `heal()` 与战斗端启动自改名/扫描存在 1.5s 盲区竞态（可运行期把 `.ver.dat` 搬回或复制为 `version.dll`） | **已证实** | `risk/proxy/version_proxy.c:505-507,590`；`risk/proxy/__init__.py:209,217`；本机 `20:56:01`/`20:56:03` 实证 |
| 20:45:20(`18_64`) 出现「补回 1 个」而 20:48:46(`3_64`) 未出现，系因 `3_64` 未改名导致 `deployed()` 数量未减少 | **已证实** | `risk/guard.py:280-283`；`risk/proxy/__init__.py:109-121,222`；诊断日志对比 |
| `uninstall()` 只删 `hashes` 命中的 `version.dll` 与 `.ver*.dat`，不删 `heal()` 未登记的旧哈希或 `.bak-*` | **已证实** | `risk/proxy/__init__.py:163-229,268,297-331`；`toolbox/backend.py:883-892` |
| `3_64` 单次启动 `proxy.log` 0 行且未改名的精确原生加载失败原因 | **待跨分支合并** | 需结合子代理 1 对 `version_proxy.c` `DllMain`/`SetTimer` 及子代理 3 对中文路径/VBS/Win11 环境的分析 |
