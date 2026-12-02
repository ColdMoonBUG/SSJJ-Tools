# 子代理 C：外部路线兼容性约束与分步对照验收清单（subC_external_boundary.md）

> 依据文件：`d:\Ccode\ssjjmeihua\agent-game\evidence\subC_anticheat_analysis.md`、`d:\Ccode\ssjjmeihua\agent-game\target.md`、`d:\Ccode\ssjjmeihua\agent-game.md` 第 6、8、8.1 节
> 适用范围：本机受控测试环境，严格遵守第三轮红线（不关闭、不禁用、不篡改、不绕过任何反作弊组件，不解除进程句柄保护）。

---

## 一、外部路线三项核心能力的已知兼容性约束与风险分级

| 能力模块 | 涉及标准 API / 窗口属性 | 关联保护组件 | 已知约束与边界 | 风险分级 | 建议应对原则（不绕过） |
|---|---|---|---|---|---|
| **1. 常规只读进程信息查询** | `CreateToolhelp32Snapshot`、`OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION \| PROCESS_VM_READ)`、`EnumProcessModulesEx`、`ReadProcessMemory` | `npggNT64.des`、`ACE-BASE`（内核对象回调） | 历史资料提示 `CreateToolhelp32Snapshot` / `NtReadVirtualMemory` 曾无拦截，但当前版本若战斗端运行期加载 `ACE-BASE` 或 GameGuard 内核对象回调，跨进程 `OpenProcess` 请求 `PROCESS_VM_READ` 可能被剥离权限或直接返回 `ERROR_ACCESS_DENIED (5)`；若未加载句柄保护则可正常只读。 | **中（待实测定级）** | 仅使用最小只读权限；遇到错误码 `5` 或 `299` 时立即降级为「不可用」状态并记录原始错误码，不尝试提权绕过或解除句柄保护。 |
| **2. 独立桌面透明窗口（WinForms Overlay）** | `WS_EX_TOPMOST`、`WS_EX_LAYERED`、`WS_EX_TRANSPARENT`、`WS_EX_TOOLWINDOW`、`SetLayeredWindowAttributes` | `npsc64.des`（窗口枚举与 `ExStyle` 组合扫描） | `npsc64.des` 已知会扫描覆盖在游戏客户区之上的顶置透明点击穿透窗口（`TOPMOST + LAYERED + TRANSPARENT` 组合）并结合 `GetWindowThreadProcessId` 关联外部进程。此外，全屏独占模式下顶置窗口可能无法显示，需使用无边框窗口/窗口化模式。 | **中高（已证实检测面）** | 仅在窗口化/无边框模式下测试；独立验证窗口显示是否触发 `npsc64.des` 警告、报错或退出；提供明确启停热键与退出销毁。 |
| **3. 标准桌面鼠标输入** | `SendInput(INPUT_MOUSE)`（相对位移 `MOUSEEVENTF_MOVE`） | GameGuard / ACE 输入过滤与服务端行为规则 | 标准用户态 `SendInput` 产生的事件带有 `LLMHF_INJECTED` 标志，部分反作弊环境会直接屏蔽或丢弃注入标志的鼠标移动；此外，过快的瞬时视角跳变可能触发服务端异常行为判定。 | **中（待实测定级）** | 仅采用按住热键触发的平滑相对位移；实测若输入被丢弃或无效，如实记录为「系统/保护层屏蔽」，不引入内核驱动或底层钩子。 |

---

## 二、四步最小对照测试流程

> **对照原则**（`agent-game.md` 第 6 节）：每次只改变一个变量；每步完成后核对游戏进程存活、日志与事件查看器，再进入下一步。

### 步骤 0：基线对照（无任何辅助程序）
- **前置条件**：
  - 确认 `battle\*_64\` 目录下无 `version.dll`、`.ver*.dat`、`version.dll.bak-*` 残留；
  - 确认本机未运行任何自定义工具或调试器；
  - 正常通过官方微端启动《生死狙击》并进入可控测试房间/训练场。
- **观察指标**：
  - 记录 `SSJJ_BattleClient_Unity.exe` 的 PID、路径、内存占用与帧率基线；
  - 只读查询 `Win32_SystemDriver` / `Win32_Service`，记录哪些驱动/服务从 `Stopped` 变为 `Running`（重点核对 `ACE-BASE`、`ACE-CORE203`、`npggsvc`）；
  - 连续停留 ≥ 2 分钟，确认无异常退出、`battle\<sid>_64\log\error.log` 无新增反作弊报错。

### 步骤 1：仅启动独立透明窗口（WinForms Overlay）
- **前置条件**：步骤 0 基线正常，游戏处于窗口化/无边框模式，测试角色在可控场景内。
- **操作**：仅启动独立透明覆盖窗口（不打开游戏进程句柄、不读取内存、不发送任何鼠标输入），仅绘制静态测试框与状态文字，测试热键显隐切换。
- **观察指标**：
  - 透明窗口能否正确贴合游戏客户区、点击穿透是否正常、DPI 与窗口拖动时位置是否跟随；
  - 停留 ≥ 3 分钟，观察是否触发 GameGuard 弹窗、进程退出、`error.log` 新增记录或 Windows 事件日志异常（Event ID 1000/1002）。

### 步骤 2：仅运行 `probe_runtime.py` 只读查询
- **前置条件**：关闭步骤 1 的透明窗口，确认游戏进程仍正常存活。
- **操作**：运行 `probe_runtime.py` 执行最小只读探测（枚举进程模块、`OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ)`、读取模块 PE 头前 64 字节）。
- **观察指标**：
  - 记录 `OpenProcess` 返回句柄状态及 `GetLastError()`（区分 `0` 成功、`5` 拒绝访问、`299` 部分复制）；
  - 记录 `EnumProcessModulesEx` 与 `ReadProcessMemory` 实际读取字节数及错误码；
  - 探测结束后观察 ≥ 2 分钟，确认游戏进程未因只读查询发生异常退出或风控提示。

### 步骤 3：启停标准桌面鼠标输入（`SendInput`）
- **前置条件**：游戏窗口处于前台焦点状态，角色在可控训练/测试场景内。
- **操作**：按住指定触发热键，发送小幅平滑相对鼠标位移（例如单次 `dx=+5, dy=0`），随后松开热键停止。
- **观察指标**：
  - 游戏内准星/视角是否按预期平滑移动，是否存在被拦截、丢弃或抖动；
  - 松开热键后输入是否立即完全停止，无持续偏移或按键/鼠标状态残留；
  - 观察 ≥ 2 分钟，记录是否出现客户端报错、断开连接或服务端异常提示。

---

## 三、异常与受阻记录模板

在实机执行上述四步时，按以下格式逐条记录真实输出（状态仅使用：`通过 / 失败 / 未执行 / 不适用`）：

| 步骤 | 测试时间 | 游戏构建/PID | 运行中保护驱动 | 执行操作 | API/窗口返回与错误码 | 观察到的现象（存活/报错/退出码） | 判定状态 | 证据文件路径 |
|---|---|---|---|---|---|---|---|---|
| 步骤 0（基线） | YYYY-MM-DD HH:MM | | | 正常进场停留 2 分钟 | — | | 未执行 | |
| 步骤 1（Overlay） | YYYY-MM-DD HH:MM | | | 启动静态透明窗口 | | | 未执行 | |
| 步骤 2（只读探测） | YYYY-MM-DD HH:MM | | | `probe_runtime.py` | `OpenProcess`=`?`, `RPM`=`?` | | 未执行 | |
| 步骤 3（标准输入） | YYYY-MM-DD HH:MM | | | `SendInput` 小幅位移 | `SendInput` 返回=`?` | | 未执行 | |

---

## 四、退出与恢复检查项

每轮测试结束或程序退出后，逐项核对以下恢复条件：
1. **窗口与进程清理**：独立 Overlay 窗口已销毁，无残留后台进程或托盘图标。
2. **句柄与资源释放**：所有已打开的目标进程句柄已调用 `CloseHandle` 释放，无挂起工作线程。
3. **输入状态恢复**：无残留的鼠标/键盘按下状态或全局热键占用，正常桌面与游戏操作不受影响。
4. **目录与系统环境零残留**：游戏安装目录（`battle\*_64\`）无新增/修改文件；未修改系统服务、驱动配置、注册表或 `hosts`。
5. **游戏端正常退出**：游戏客户端可正常退出至桌面，Windows 应用程序事件日志无新增崩溃（1000）或挂起（1002）记录。
