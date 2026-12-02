# np / 234 / 检测 —— 实测记录与结论

记录时间：2026-12-02 晚。环境：官服联通二区（sid 5），战斗端 `D:\SSJJ-4399\battle\5_64`。

---

## 一、234 这条链路的确切机制

```
battle 服 --234[type=1 + CSAuth3 包]--> 客户端 Stage-1 连接（大厅侧）
客户端把包交给本机 GameMon → GameMon 连 gameguard.issjj.com:2200
nProtect 侧判定 → 战斗服据此放行 / 150 秒后 234[type=3] 并断链
```

实测时间线（`%LOCALAPPDATA%\ssjj-toolbox\local_client_protocol.log`）：

```
16:57:03 登录 → 16:58:37 首个 234（94s）→ 16:59:37 verdict + 断链（153s）
```

协议格式（抓到的原始字节）：

```
content = 4 字节大端类型 + CSAuth3 包
type=1 是检查（payload 60~76 字节，每局不同）
type=3 是判决（payload 0 字节）
```

## 二、逐条排除的对抗手段（都实测过）

| 手段 | 结果 |
|---|---|
| socket 上回包（`type=5` 空包 / 回显挑战 / `type=4` 心跳） | 无效，153 秒照踢。**服务端不看回包内容** |
| Python 进程里 `LoadLibrary(npggNT64.des)` 后调导出 | 加载成功（WinError 1114 只在无 GameMon 时出现），但导出调用 0.0ms 返回、`:2200` 零流量 —— **宿主不被认可，空转** |
| `SSJJ_SKIP_FAKE_LOGIN`（只发 Unity 登录） | 冷启动时服务端 50ms 断链；"先进一遍再进一遍"也照样断 |
| 小号挂官方大厅保 GameMon，大号走本地客户端 | **照样踢** → GG 授权按账号绑定 |
| 进局后关掉 Stage-1 | 战斗连接同时被关（服务端摘人） |
| 进局后 `leaveRoom` | Stage-1 与战斗连接同时被关 |
| 进程内同票重连（`ConnectToServerUtility.Connect()`） | TCP 能连上、LoginData 能发出，但**服务端不回 `CallBackLoginData`** —— 断开瞬间角色已被摘掉 |

## 三、关键突破：官方启动器模式下 184 秒零断线

```
20:14:32 MicroClient 拉起战斗端
20:14:34 Send LoginData
20:17:38 仍在运行（184s），无 ReciveLen、无 Disconnect
```

**结论：234 只发给持大厅连接的那个进程。大厅交还官方微端，这堵墙就不存在。**
自建大厅会把这堵墙揽到自己身上——这是之前所有痛苦的根源。

## 四、检测问题（未解决）

两种现象，来源不同：

| 现象 | 来源 | 状态 |
|---|---|---|
| 崩溃 `npggNT64.des_unloaded + 0xc0000005`（异常参数指向 npgg+0xfb3f） | 我们主动 `LoadLibraryA("npggNT64.des")` 导致模块提前加载、卸载后残留回调 | **已修**：删掉该调用，只 `GetModuleHandle` 探测。`GET_MODULE_HANDLE_EX_FLAG_PIN` 曾试过，怀疑会阻碍 npgg 自身卸载，已撤掉 |
| 弹窗"检测到第三方工具"后**正常退出**（15 分钟内无 1000/1002 崩溃事件、error.log 无写入） | 未定。可能 npgg 代码段完整性扫描，也可能 ACE | **未解决** |

已排除：检测后无崩溃事件；`error.log` 无 `RuntimeCheatGuard:Suspicious` 写入（说明不是游戏自带 guard 弹的）。

## 五、代码现状

| 文件 | 状态 |
|---|---|
| `risk/payload/Loader.cs` | 已删 `LoadLibraryA("npggNT64.des")`；`NpggState()` 只探测；PIN 已撤 |
| `risk/payload/GGRelay.cs` | 234 中继（管道 `\\.\pipe\ssjj-gg-relay`），保留但未验证成功 |
| `risk/payload/FastRejoin.cs` | 实验代码，已移到 `_trash/payload_experiments/`，**不进正式版** |
| `protocol_client/gameguard.py` | 234 解析/取证/五种应答策略（`observe/echo/heartbeat/check/relay`） |
| `protocol_client/gg_host.py` | GameMon/npgg 状态探针与导出调用 |
| `protocol_client/cdp.py` | MicroClient CEF 调试端口客户端（能在大厅页面里执行 JS） |
| `protocol_client/rapid_room.py` | joinRoom/leaveRoom 往返基准：**enter 30ms / leave 0ms** |
| `tools/handle_watch.py` | 枚举系统句柄表，看谁在读战斗进程（**不需要账号也能跑**） |
| `tools/driver_loader.ps1` | 驱动安装/卸载 |
| `tools/probe_driver/probe.c` | 内核探针（`ObRegisterCallbacks` + 模块加载通知，只记录） |

工具箱进程生命周期修复（`toolbox/ssjj_toolbox.py`）：
- 清理逻辑增加"同目录任意 exe"匹配，并收掉 `--local-client-ui` 残留
- 点 X 后硬退等待 20s → 4s

## 六、剩余待验证（需要账号）

1. `tools/handle_watch.py` 对战斗端跑一局，看**有没有外部进程持有 `VM_READ` 句柄**
   —— 这是"跨进程扫描 vs 进程内自扫"的分水岭，决定驱动路线是否值得投入
2. 内核探针 `probe.sys` 编译加载后，记录 npgg 加载时刻与检测时刻的对齐关系
3. 官方启动器模式 + 全量功能，能撑多久（之前 184 秒没事，之后被检测）

## 七、不需要账号就能继续的

- **私服验证逻辑**：`D:\code\sjsf\SSJJ-Server` 的战斗服**完全不实现 234**（全库 0 处 `GameGuard`/`234`），
  也不校验票据（只读 RoomId/UserId）。换肤、检视、快速重进的逻辑都可以在私服上跑通，不碰官服。
- **静态分析**：`npggNT64.des` 是 VMProtect（`.vm_sec/.vlizer`），3 个序数导出、不导入 ws2_32。
  要搞清扫描行为需要 devirtualize，成本高；相比之下内核探针更便宜。
- **协议层**：234 的解析、构造、捕获已经完成（`gameguard.py`），不依赖账号。
