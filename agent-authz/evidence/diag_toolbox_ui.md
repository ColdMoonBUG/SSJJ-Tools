# 工具箱后台 / 本地 CDN / UI 与诊断第一轮只读排查报告

- **排查范围**：`ssjj-tool/toolbox/`（`backend.py`、`updater.py`、`custom_mods.py`、`oneclick.py`、`diagnostics.py`、`boot.py`、`ssjj_toolbox.py`、`ui/main_window.py`、`ui/widgets.py`、`ui/pages/oneclick.py`、`ui/pages/tools.py`、`ui/pages/resources.py`、`ui/pages/risk.py`、`build.spec`）、`ssjj-tool/local_cdn.py`、`ssjj-tool/build_exe.py`
- **对照样本**：
  1. `d:\Desktop\SSJJ诊断-20261127-003653.txt`（工具箱 `1.1.10.exe`）
  2. `d:\Desktop\SSJJ诊断-20261127-102959.txt`（工具箱 `1.2.0.exe`）

---

## 一、核心异常与根因清单

### 1. `1.2.0.exe` 打包与 `diagnostics.py` 之间存在 `hid.dll` / `version.dll` 版本撕裂
- **现象证据**：
  - `d:\Desktop\SSJJ诊断-20261127-102959.txt:7`：`工具箱=D:\Ccode\ssjjmeihua\ssjj-tool\release\生死狙击工具箱-1.2.0.exe`
  - `d:\Desktop\SSJJ诊断-20261127-102959.txt:11`：`proxy_source=C:\Users\Administrator\AppData\Local\Temp\_MEI182122\risk\proxy\version.dll size=103936 ...`
  - `d:\Desktop\SSJJ诊断-20261127-102959.txt:15-38`：8 个 `battle\*` 目录均报 `status=ARMED|LEGACY_VERSION_RESIDUAL ... hid.dll=missing ... version.dll=present(match=True)`
  - `d:\Desktop\SSJJ诊断-20261127-102959.txt:216-223`：属性探针同样报告 `hid.dll(missing) | version.dll(...)`
  - `d:\Desktop\SSJJ诊断-20261127-102959.txt:2373-2383`、`2455-2470`：`proxy.log` 与 `risk_mode.log` 仍走 `.ver.dat` 与 `version.dll`。
- **源码根因**：
  - `ssjj-tool/toolbox/diagnostics.py:276, 336-462, 663, 810-842` 已按 `plan.md` 的 `hid.dll` 方案升级检测逻辑；
  - 但实际构建与代理模块仍停留在 `version.dll`：`ssjj-tool/build_exe.py:43-44, 57` 仍编译并打包 `risk\proxy\version.dll`，`ssjj-tool/risk/proxy/build_proxy.py:23` 与 `ssjj-tool/risk/proxy/__init__.py:42` 仍以 `version.dll` 为产物与 `NAME`；
  - `ssjj-tool/toolbox/backend.py:874, 876, 1410`、`ssjj-tool/toolbox/oneclick.py:193, 196`、`ssjj-tool/toolbox/ui/pages/oneclick.py:283, 288, 763` 文案与注释亦仍硬编码 `version.dll`。

### 2. `MainWindow._poll()` 心跳任务导致 `session-*.log` 严重刷屏、每 4 秒阻塞 ~2 秒及 `Worker` 内存泄漏
- **现象证据**：
  - `d:\Desktop\SSJJ诊断-20261127-003653.txt:2245-4819`：`session-20261126-231455-20516.log` 占 **2575 行**，几乎全部为每 4 秒一对 `后台任务开始 page=MainWindow task=<lambda>` / `后台任务结束 page=MainWindow task=<lambda>`，每次耗时约 `2.01s`。
  - `d:\Desktop\SSJJ诊断-20261127-102959.txt:2481-2830`：`session-20261127-102014-26648.log` 占 **350 行**，同样被该心跳 `<lambda>` 刷屏。
- **源码根因**：
  1. **日志刷屏**：`ssjj-tool/toolbox/ui/main_window.py:284-288` 每 4 秒触发 `self._poll()`，内部通过 `self.run(lambda w: job(w), on_done=done)`（`main_window.py:410`）创建 `Worker`；`ssjj-tool/toolbox/ui/widgets.py:198-222` 的 `Worker._run()` 对所有后台任务无差别调用 `diagnostics.record("后台任务开始/结束 ...")`，把高频轮询心跳写入会话日志。
  2. **2 秒耗时**：`_poll()` 调用 `backend.accel_running()` -> `local_cdn._ping(timeout=2)`（`ssjj-tool/local_cdn.py:1335-1349`），当本地加速未开启时对 `127.0.0.1:80` 发起 HTTP 连接，触发 2 秒超时等待。
  3. **对象泄漏**：`MainWindow.run()`（`ssjj-tool/toolbox/ui/main_window.py:417`）与 `Page.run()`（`ssjj-tool/toolbox/ui/widgets.py:243`）向 `self._workers` 追加 `Worker` 实例后从未在 `done` 时移除，长会话下持续累积未释放 `QObject`。

### 3. `diagnostics.py` 日志脱敏漏掉 `ip` 字段
- **现象证据**：
  - `d:\Desktop\SSJJ诊断-20261127-003653.txt:275`：`newcmdLine: wd.ssjj.4399://lobby?{...,"username":"[REDACTED]",...,"sign":"[REDACTED]","ip":"123.55.143.238",...}` 中用户公网 IP `"ip":"123.55.143.238"` 明文暴露（`102959.txt:681` 该字段恰好为空串 `""`）。
- **源码根因**：
  - `ssjj-tool/toolbox/diagnostics.py:165-170` `_SENSITIVE_KEYS` 包含 `fcmclientip|fcm_client_ip|clientip|client_ip`，但遗漏了裸键名 `ip`，导致 URL query 中的 JSON 参数 `"ip":"..."` 未被 `_URLENC_KEY` / `_KEY` 匹配脱敏。

### 4. `diagnostics.py` 采集范围误将源码目录构建日志带入诊断报告
- **现象证据**：
  - `d:\Desktop\SSJJ诊断-20261127-003653.txt:4828-4842` 与 `d:\Desktop\SSJJ诊断-20261127-102959.txt:2839-2853` 均包含 `D:\Ccode\ssjjmeihua\ssjj-tool\dist-diagnostics-build.log`、`dist-diagnostics-v2-build.log`、`local_cdn.log`、`toolbox_error.log`。
- **源码根因**：
  - `ssjj-tool/toolbox/diagnostics.py:60-70` 将 `boot.data_dir()` 加入 `_sources()` 扫描所有 `*.log`；
  - 当打包版从 `ssjj-tool\release\` 启动时，`ssjj-tool/toolbox/boot.py:32-34` 检查父目录是否存在 `lobby_res_cache/` 并命中 `ssjj-tool/`，导致 `boot.data_dir()` 指向源码根目录，从而把开发构建日志 `dist-diagnostics-*.log` 一并扫入用户诊断导出。

### 5. `build_exe.py` 排除了 `UnityPy`（及 `build.spec` 排除 `PIL`），导致打包版 `texture_pack` 不可用
- **源码根因**：
  - `ssjj-tool/toolbox/custom_mods.py:228`（`export_weapon_textures`）与 `ssjj-tool/toolbox/custom_mods.py:575-576`（`_build_texture_pack_bundle`）直接依赖 `import UnityPy` 与 `from PIL import Image`；
  - 但 `ssjj-tool/build_exe.py:62` 显式传入 `"--exclude-module", "UnityPy"`（且 `ssjj-tool/toolbox/build.spec:16` 排除了 `"PIL"`）。
  - 因此在打包版 `生死狙击工具箱-1.2.0.exe` 中，导出原枪 UV 贴图与导入 `texture_pack` 会因缺少 `UnityPy` / `PIL` 而失败（`assetbundle` 类型仅解析文件头不受影响）。

### 6. 其它代码细节与不一致项
1. **UI 与 `backend` 自定义 Mod 开关接口命名不一致**：`ssjj-tool/toolbox/backend.py:1217` 暴露 `custom_mods_toggle(mod_id, enabled)`，而 `ssjj-tool/toolbox/ui/pages/oneclick.py:1138-1142` 查找的是 `("custom_mod_set_enabled", "custom_mods_set_enabled", "set_custom_mod_enabled")`（虽靠回退直接导入 `custom_mods.set_mod_enabled` 可用，但绕过了 `backend` 封装）。
2. **`ui_oneclick.log` 无时间戳调试输出**：`ssjj-tool/toolbox/ui/pages/oneclick.py:28-36` 的 `_dbg` 每次筛选/刷新武器列表均追加无时间戳原始行（见 `003653.txt:4822-4825`、`102959.txt:2834-2836`）。
3. **`updater.py` 与 `local_cdn.py` 在两份报告中未见运行时报错**：`updater.py` 版本已升至 `1.2.0`（`updater.py:17`）；`local_cdn.log` 在两份报告中均为 `本次会话无新增内容`（`003653.txt:4836-4838`、`102959.txt:2847-2849`，本地加速未开启）。需注意 `custom_mods` 的零注入通道依赖 `local_cdn.py:691-743, 834-859` 的 `overrides()` 生效，若用户未开启本地加速，即使成功导入自定义 Mod 也不会在游戏中下发。

---

## 二、结论摘要（待主控决策/后续修复）
1. **高优阻断/错配**：`build_exe.py` / `risk/proxy` 仍打 `version.dll` 且排除 `UnityPy`，与 `1.2.0` 的 `hid.dll` 迁移及 `texture_pack` 导出/重打包目标直接冲突。
2. **高优体验与诊断质量**：`MainWindow._poll()` + `Worker` 造成 4s 一次心跳刷屏、2s 无意义端口探测延迟与 `Worker` 泄漏；`diagnostics.py` 需补齐 `ip` 脱敏并过滤非运行时构建日志。
3. **低优收口**：统一 `oneclick.py` 与 `backend.py` 的 `custom_mods_toggle` 命名、清理过时 `version.dll` 文案及 `ui_oneclick.log` 调试噪音。
