# SSJJProbe —— 检测探针驱动

只做一件事：**记录** npgg 怎么碰到我们进程的。不做任何 hook、不摘链、不改内核结构，所以不碰 PatchGuard，最坏情况是加载失败。

## 它记录什么

| 回调 | 记录内容 | 回答什么问题 |
|---|---|---|
| `ObRegisterCallbacks(PsProcessType)` | 谁在打开目标进程、要什么权限（只记 `VM_READ/WRITE/OPERATION`） | npgg 是**跨进程**扫我们，还是在进程内自扫 |
| `PsSetLoadImageNotifyRoutine` | `npggNT*` / `npsc*` / `GameMon*` / `ACE*` 的加载时刻与加载方 PID | 检测组件是何时进场的，和被检测时刻对齐 |

## 编译（需要 WDK）

本机没有 WDK，也没有 MSVC，所以这里编不出来。目标机器上：

1. 装 **Visual Studio 2022** + **Windows Driver Kit (WDK)**
2. 新建 `Empty WDM Driver` 工程，把 `probe.c` 加进去
3. 配置选 `Release x64`，生成 → 得到 `probe.sys`
4. 测试签名环境（否则 DSE 拦，报 `577`）：

```powershell
bcdedit /set testsigning on
# 重启后生效；再用 makecert/signtool 自签，或直接在测试模式下加载
```

## 加载 / 卸载

```powershell
# 管理员
.\tools\driver_loader.ps1 -Path .\probe.sys -Name ssjjprobe
.\tools\driver_loader.ps1 -Name ssjjprobe -Status
.\tools\driver_loader.ps1 -Name ssjjprobe -Unload
```

## 读日志

```powershell
python tools\probe_driver\probe_client.py --name SSJJ_BattleClient_Unity.exe --seconds 600
```

## 怎么判读

- **只在 `模块加载` 里出现 npgg/npsc，没有任何 `句柄打开` 记录**
  → 它是进程内自扫。你手上那个 `Drive.vmp.sys`（`ObRegisterCallbacks` 句柄保护）对它无效，
  只能回到“不改代码段”或“接受检测”。
- **进局后每隔一段时间出现 `句柄打开 owner=<GameMon 或 npsc 的 pid> access=VM_READ`**
  → 是跨进程扫描。句柄保护驱动立刻有效，而且我们能精确知道扫描周期（
  两条记录的时间差就是它的心跳）。
- **`句柄打开` 的 owner 是战斗端自己** → 进程内自扫，同样判死驱动路线。

## 注意

- 驱动只读不写，`PreOperation` 永远返回 `OB_PREOP_SUCCESS`，不修改任何权限。
- 日志缓冲固定 512 条，读一次清空，别指望长时间留存。
- 这是**观测工具**，不是过检测手段。观测完就卸载。
