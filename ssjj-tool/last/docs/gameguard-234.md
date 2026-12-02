# method=234（GameGuard CSAuth3 心跳）对抗方案

目标：让独立 Python 本地客户端进官服对局后不再在 ~150 秒被战斗服踢线。
适用范围：`ssjj-tool` 本地客户端（`protocol_client`）全部进局路径。

---

## 一、实测现象（先对齐事实）

`%LOCALAPPDATA%\ssjj-toolbox\local_client_protocol.log`，2026-12-02 一次真实对局：

| 时刻 | 事件 |
|---|---|
| 16:57:03.733 | `stage1 connect` |
| 16:57:03.894 | `stage1 login_ok=True` |
| 16:58:37.273 | **`stage1 recv method=234`**（登录后 94 秒，第一次下发） |
| 16:59:37.653 | **`stage1 recv method=234`** 同一帧 `relay_error=ConnectionError` |
| 16:59:37.654 | `relay_end elapsed_s=153 reason=peer_closed` |
| 16:59:43.838 | `unity process_exit elapsed_s=159 code=4294967295` |

即「90 秒下发 + 60 秒宽限 = 153 秒断链」，和描述完全吻合。
16:59:37 那一发是和断链同帧到达的，性质上更像**判决**（type=2/3）而不是第二次检查。

## 二、机制与证据链

```
battle 服 ──234{Data = 4B 大端类型 + CSAuth3 包}──> 客户端
                                                   │
                             type=1 时把 CSAuth3 包交给本机 GameGuard
                                                   │
                                             GameMon64.des ──> gameguard.issjj.com:2200
                                                   │
                                          nProtect 侧判定 → 战斗服据此放行/踢线
```

证据：

1. `Assembly-CSharp`（解密后）`ExecuteGG` 常量：
   `S2C_CHECK=1 / S2C_VERSION_ERROR=2 / S2C_AUTH_ERROR=3 / C2S_HEART_BEAT=4 / C2S_CHECK=5`。
2. `GameguardDataHandler.Handle`（`Assets.Sources.Systems.PacketHandle.Handlers`）：
   `data.Data` 前 4 字节按大端 int 取类型；`type==1` 调
   `SendCSAuth3ToGameMon(ptr, size, 0)`；`type==2/3` 直接 `Logger.ErrorFormat("认证失败")` + `Application.Quit()`。
3. `MicroClient64/debug.log`：`GameGuardManager.cpp(462) np check error 620`。
   620 = 客户端没能和 GameMon 建链 —— 也就是「进程里有 npgg，但没有活的 GameGuard 会话」。
4. `npggNT64.des` 的 PE 结构（`dumpbin` 等效解析）：
   `.vm_sec` / `.vlizer`（VMProtect），3 个**只有序数**的导出（names=0），
   导入表 `USER32/ADVAPI32/VERSION/CRYPT32/WINTRUST/KERNEL32/ntdll`，**没有 ws2_32**。
   → 真正的联网在 `GameMon64.des` 里，npgg 只是进程内的转发桩，用 IPC 找 GameMon。
5. `MicroClient64/config/platform_ace.ini`：`game_guard_server_host=gameguard.issjj.com:2200`。

## 三、结论：为什么「在 socket 上伪造心跳」几乎一定失败

- 挑战是 nProtect 服务器签发的一次性数据，校验在 **nProtect 侧**，不在游戏服务端。
- 游戏服务端只做两件事：把挑战转给客户端、等结果。客户端这一侧没有任何「自己算出应答」的代码
  （`SendCSAuth3ToGameMon` 在解密后的程序集里就是 `ret`，IL 只有 1 字节），
  应答由 GameGuard 完成。
- 所以：**任何自造的字节都不是「合法应答」，除非实测证明服务端只看「有没有回包」**。
  这一点必须用实验证伪，不能靠猜 —— 见下面 E1。

## 四、四条路线（按成本排序）

### E0 取证（必做，10 分钟，零风险）

现在还没有任何 234 的**原始字节**。先把它拿到手，后面所有判断都靠它。

```powershell
$env:SSJJ_GG_MODE="observe"     # 默认值，只落盘不回包
python -m protocol_client.ui_server --auto-login-profile --sid 5
# 进局后等 ~100 秒，然后看：
#   protocol_client\captures\gg\234_<时间>_t1.bin     <- 挑战原文
#   protocol_client\captures\gg\gg.log                <- 事件流水
#   python -m protocol_client.gg_host status           <- npgg 到底在不在战斗端里
```

判据：
- `234_*_t1.bin` 存在 → 拿到了 CSAuth3 挑战包；
- `gg_host status` 里战斗端 `npgg=已加载` → npgg 已经进了进程，只是没有 GameGuard 会话；
- 断链前那一发是 `_t3.bin`（`S2C_AUTH_ERROR`）→ 确认服务端下的是判决，回包无用。

### E1 服务端到底认不认「在途应答」（30 分钟，一次对局）

用三种回包各打一次，比对断链时刻：

| 模式 | 行为 | 期望 |
|---|---|---|
| `observe` | 不回（现状） | 153 秒断链 |
| `check` | 回 `234[type=5]` 空 body | 若仍 153 秒 → 服务端不看回包 |
| `echo` | 回 `234[type=5]` + 原样回显挑战 | 若仍 153 秒 → 回包内容不参与判定 |
| `heartbeat` | 回 `234[type=4]` | 同上 |

```powershell
$env:SSJJ_GG_MODE="echo"        # 或 check / heartbeat
```

- 只要三组都是 ~153 秒 → **这条路彻底关闭**，直接跳 E2。
- 只要有一组明显延长或不再断 → 说明服务端在做「有没有回包」的弱校验，
  那就以该回包为骨架继续做下去（这时才算真正的「伪装心跳」）。

### E2 把挑战喂给本机 GameGuard（主线，最可能成功）

关键洞察：`npggNT64.des` 不联网，它只是把包转发给 `GameMon64.des`。
也就是说，**只要有一个 npgg 会话把这份 CSAuth3 包转发给 GameMon，认证就在 GG 通道完成，
和「哪个进程持有这条游戏 socket」无关**。

两种喂法：

**(a) 进程内直接调用（最省事，先试这个）**

```powershell
python -m protocol_client.gg_host load      # 在本进程 LoadLibrary npggNT64.des 并打印 3 个序数导出
python -m protocol_client.gg_host call --payload captures\gg\234_xxx_t1.bin --ordinal 3
```

> 实测（2026-12-02，本机，`npggsvc` = STOPPED、GameMon 未运行）：
> `LoadLibrary(npggNT64.des)` 直接返回 `OSError [WinError 1114] DllMain 初始化例程失败`。
> 进程没有被杀，只是 npgg 拒绝初始化 —— 符合「它找不到 GameMon 就退出」的判断。
> 所以这一步必须在 **GameMon 已经起来** 的前提下复测：
> 先走一次官方微端进大厅（`GameMon64.des` 会留下来），再 `gg_host load`。

- `load` 之后进程还活着 → npgg 接受了这个宿主，`SSJJ_GG_MODE=relay` 就能自动喂包：
  ```powershell
  $env:SSJJ_GG_MODE="relay"
  ```
- `load` 之后进程直接消失 → npgg 的宿主校验把进程杀了，走 (b)。

**(b) 交给战斗端里的 npgg（管道）**

战斗端 `SSJJ_BattleClient_Unity.exe` 是官方进程，npgg 已在里面。给它加一个管道端，
由托管载荷调用等价于 `SendCSAuth3ToGameMon` 的导出：

```csharp
// 复用仓库现有 version.dll 代理 + Loader 框架加载；管道 \\.\pipe\ssjj-gg-relay
// 请求 b"GG01" + 4B 小端长度 + payload，应答 b"OK  "/b"ERR " + 4B 长度 + 文本
static void OnPayload(byte[] packet) {
    var h = Native.LoadLibraryA("npggNT64.des");
    if (h == IntPtr.Zero) h = Native.GetModuleHandleA("npggNT64.des");
    var fn = Native.GetProcAddress(h, (IntPtr)ORDINAL);   // 默认 3，可用 SSJJ_GG_ORDINAL 调
    var buf = Marshal.AllocHGlobal(packet.Length);
    try {
        Marshal.Copy(packet, 0, buf, packet.Length);
        ((delegate* unmanaged<IntPtr, uint, uint, void>)fn)(buf, (uint)packet.Length, 0u);
    } finally { Marshal.FreeHGlobal(buf); }
}
```

Python 侧不用改：`SSJJ_GG_MODE=relay` 时 `gg_host.feed_csauth()` 优先用本进程 npgg，
没有就写管道。

前置条件：**GameMon 必须在跑**（`npggsvc` 服务或官方微端把 `GameMon64.des` 拉起来）。
当前机器上 `npggsvc` 是 `STOPPED`，`gg_host status` 会直接告诉你。

序数（3 个里哪个是 CSAuth3）不用猜：`call` 换序数各打一次，
看 `GameMon64.des` 是否新开/加流量到 `gameguard.issjj.com:2200`（`netstat -ano | findstr 2200`），
有反应的那个就是。

### E3 屏蔽下发（旗标矩阵，零侵入）

服务端是否下发 234，很可能取决于登录/启动时自报的 NP 能力。四个开关已经接好：

| 环境变量 | 默认 | 作用 |
|---|---|---|
| `SSJJ_NP_OPEN` | `1` | 战斗端 `-npopen` |
| `SSJJ_NP_GRAY` | `0` | 登录包 `#202`（NpGray） |
| `SSJJ_BATTLE_LOGIN_TYPE` | `2` | 登录包 `#200`（2=Fake，1=Unity） |
| `SSJJ_SKIP_FAKE_LOGIN` | `0` | 完全不做 Fake 预登录，让官方战斗端独持连接 |

`SSJJ_SKIP_FAKE_LOGIN=1` 的意义：Python 不持 Stage-1 socket，就不会收到 234，
对局由官方进程自己维持。代价是 Python 失去了这条连接的控制权（本地透视/自瞄读的是进程内存，
不受影响）。

### E4 保底：踢线感知 + 自动重进

E2 没打通时，至少在断链瞬间自动重连同一房间，把「长时间对局」变成「无感重进」。
`run_battle_proxy_relay` 已经在 `relay_end reason=peer_closed` 处拿到了断链原因，
接一个重连回调即可（房间 slot 在服务端通常保留一段时间）。

## 五、代码位置

| 文件 | 作用 |
|---|---|
| `protocol_client/gameguard.py` | 234 解析/构造/落盘，`SSJJ_GG_MODE` 五种策略 |
| `protocol_client/gg_host.py` | GameMon/npgg 状态、进程内加载、CSAuth3 喂包、管道、监视 |
| `protocol_client/battle_bridge.py` | relay 里接 234 分支；E3 的四个旗标开关 |
| `tests/test_gameguard_relay.py` | 12 项离线回归（含 relay 循环不断链） |

## 六、风险与回滚

- `gg_host load` 有概率直接把当前进程杀掉（npgg 宿主校验）。别在持着对局的会话里试。
- `SSJJ_GG_MODE=relay` 在 GameGuard 不可用时只会记一行 `relay=no_pipe(...)`，不影响对局。
- E3 的旗标只影响新发起的进局，改回默认值即恢复。
- 所有实验都会在 `captures/gg/` 留原始包，出问题先看 `gg.log` 时间线。
