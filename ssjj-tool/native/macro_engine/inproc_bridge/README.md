# SSJJ 按键宏 — 客户端输入适配桥（inproc_bridge）

本目录是一个可选组件：把 `macro_engine.dll` 的回放步骤直接喂给游戏客户端的输入管线（`Assets.Scripts.Input.IDeviceInput`），
并回传少量客户端运行时状态（是否落地 / 当前武器槽），供宏的 `STEP_WAIT_STATE`（等待状态）步骤使用。

纯输入适配：只实现游戏自身的 `IDeviceInput` 接口 + 命名管道收发，不读游戏进程内存、不改客户端二进制。

## 组成

| 文件 | 作用 |
| --- | --- |
| `src/InputAdapter.cs` | `IDeviceInput` 透传适配器；按键/鼠标/滚轮事件折叠进每帧输入读取；`Install` 时缓存原设备、`Uninstall` 时原样恢复；`Reset()` 清空全部注入状态 |
| `src/ClientState.cs` | 主线程每帧缓存的状态（落地 0/1、武器槽索引），供管道线程只读 |
| `src/PeerClient.cs` | 命名管道客户端，连接 `\\.\pipe\ssjj-macro-peer`，收输入事件、答状态查询；断线时 `InputAdapter.Reset()` 防止卡键 |
| `src/BridgeController.cs` | MonoBehaviour：每帧刷新 `ClientState`，管理 PeerClient 生命周期 |
| `src/Entry.cs` | `Entry.Load()` 注入入口（与参考 payload 一致），安装适配器并启动管道 |
| `InprocBridge.csproj` / `Directory.Build.props` / `build.cmd` | 构建 |

## 构建

需要游戏客户端的托管程序集路径（`GameManagedDir`）与一份已解密/未加壳的 `Assembly-CSharp.dll` 目录（`AnalysisAssemblyDir`）：

```bat
build.cmd D:\SSJJ-4399\battle\5_64\SSJJ_BattleClient_Unity_Data\Managed D:\path\to\decrypted\battle_5_64
```

或设置环境变量 `GameManagedDir` / `AnalysisAssemblyDir` 后直接 `build.cmd`（不传参则使用 `Directory.Build.props` 默认值）。

产物：`bin\SSJJMacroBridge.dll`（net48）。已编译好的副本随包放在 `assets/macro/SSJJMacroBridge.dll`，
用现有 Mono 注入件加载并调用 `SSJJMacro.Entry.Load()`。

## 与原生引擎的配合

1. 工具箱宏页面初始化引擎后自动调用 `macro_set_peer("ssjj-macro-peer")` 作为管道**服务端**；
   桥加载后作为**客户端**自动连接、断线自动重连，连接状态通过 `EVT_SINK_STATE_CHANGED`（detail 1=连上 / 0=断开）上报并显示在页面上。
2. 桥未连接时，引擎自动回退到 SendInput 原路径（行为与升级前完全一致）；`STEP_WAIT_STATE` 在无桥且无 Python 状态源时直接跳过，不空耗超时。
3. 状态查询：`STEP_WAIT_STATE` 步骤用 `vk=state_id`、`x=期望值`、`delay_ms=超时(ms，0=只查一次)` 轮询等待。

## 已对照实际客户端程序集核对过的 API

- `Assets.Scripts.Input.IDeviceInput`：8 个成员（`AnyKey/AnyKeyDown/GetKey/GetKeyDown/GetMouseButton/GetMouseButtonDown/GetMouseButtonUp/GetAxis`），签名与 `InputAdapter` 一致。
- `Assets.Scripts.Input.InputCollector`：`SetDeviceInput(IDeviceInput)`；`Collect()` 每帧调用一次 `AnyKey/AnyKeyDown`，为真时再遍历 `GetKeyDown/GetKey(KeyCode)`；鼠标只查询 `GetMouseButton(0/1)` 与 `GetMouseButtonDown(2)`；滚轮走 `GetAxis("Mouse ScrollWheel")`。
- `Assets.Scripts.Input.UnityInput`：游戏默认设备（`Uninstall` 恢复时使用）。
- `PlayerEntity.OnGround()`、`PlayerEntity.hasCurrentWeapon / currentWeapon.Index`（`CurrentWeaponComponent.Index` 为背包槽位；`GetCurrentWeaponSlot()` 返回的是武器 id，不是槽位，未采用）。
- `Contexts.sharedInstance.player.isMyPlayer / myPlayerEntity`。

## 使用注意

- 鼠标移动：`InputCollector` 在 `GameSetting.Config.RawInput == 0` 时走 RawInput（`MouseMove.GetMovement()`），
  只有 `RawInput != 0` 时才读 `_input.GetAxis("Mouse X"/"Mouse Y")`。因此桥的鼠标移动只在该模式下生效；
  轴值会乘 2，像素差按绝对坐标差换算，必要时在宏里按实测灵敏度缩放。
- 鼠标按键：游戏只查询左/右/中键（0/1/2），侧键 X1/X2 不会被游戏读取。
- VK→Unity `KeyCode` 转换在 `PeerClient.ToUnityKey` 中显式映射（字母、数字、F1–F12、方向/编辑键、小键盘、修饰键、OEM 标点）。
- 管道读用 `PeekNamedPipe` 非阻塞轮询，`Stop()`/卸载可及时退出；断开时适配器自动 `Reset()`，不会留下卡住的按键。
