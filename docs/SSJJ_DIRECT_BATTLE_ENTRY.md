# 生死狙击：不进入房间直接进入战斗 —— 机制拆解

> 依据：官方战斗端源码 `D:\code\sjsf\_work\reverse\official\source\`（Branch `origin/release_2026_11_10`）、本机
> `battle\5_64\log\debug.log` 完整启动记录、KB §12/§17 协议实测。
> 结论一句话：**“不进房直接进战斗”本来就是战斗端的第一条启动路径** ——
> 只要拿着 `callBackStartGame` 票据并把它写进 `--la`(BootConfigData)，战斗端
> `BootController` 会在初始化完成后自动直连战斗服，全程无需大厅房间界面。

---

## 1. 核心启动链（源码证据）

```
SSJJ_BattleClient_Unity.exe --la <base62(BootConfigData)> ...
  └─ GameController.InitBootConfigFromCommand()
       解析 --la → BootConfigData → TplManager.Instance.GameBootConfig
       GameBootConfig.IsBootCmd = true
  └─ BootController.Start()                     [Assets/Scripts/BootController.cs]
       等 GameController.InitFinish == true
       只要 IsBootCmd → 调 ConnectToServerUtility.Connect()
  └─ ConnectToServerUtility.Connect()           [ConnectToServerUtility.cs]
       remoteAddress/TcpPort/UdpPort ← GameBootConfig(BattleServerIp/Port)
       Connect 成功回调：
         RoomId > 0  → 发 method 2 LoginData{ RoomId, CharId, Timestamp, Sign,
                          LoginType=Unity(1), NpGray=NpOpen }
         RoomId == 0 → 发 method 32 (null)     ← 仅“无房间凭据”占位
```

关键点：

- **判别开关就是 `--la` 里的 RoomId**。`RoomId > 0` → 直接以战斗身份登录；`RoomId == 0`
  → `method 32`（本地空配置 / 待机）。不是“必须先进大厅房间”。
- UDP 由战斗端自己的 `RawUdpSocket` 绑定后与 TCP 同端口收发，对局会话由服务端按
  `LoginData` 登记。服务端视角看的是**票据**（roomId 绑定 sign），不是“房间 UI 成员”。
- 这条路径在线上由 Flash 微端/大厅 `FakeRenderThread.fakeStart()` 组好 `--la` 再拉起
  Unity 战斗端；但**启动方是否为房成员，服务端并不因此强校验**（§17：非房主亦能拿票）。

## 2. “改战斗端参数”的通道：method 199 UnityProxyData

进入战斗端后，房间配置/模式信息不以 RoomData 直出为准，而是通过 **method 199** 由“大厅代理”
下发 JSON。战斗端内有 `UnityProxyHandler`（client 侧）与 `FakeUnityProxyHandler`（Flash 侧）两端。

| 方向 | method | Func | 载荷 |
|---|---|---|---|
| 战斗端→代理 | 199 | `getRoomInfo` / `getConfig` / `setBattleRaceType` / `LoginSucc` | `UnityProxyData{Type=1,Key=sign,repeated Params}` |
| 代理→战斗端 | 199 | `onGetRoomInfo` | `Param[0]=UTF-8 JSON` |

`onGetRoomInfo` 的 JSON（`UnityProxyHandler.OnGetRoomInfo` 实际消费）：

```json
{ "channelName": "...", "channelId": 82, "roomId": 70,
  "roomName": "...", "limitNumber": 16, "battleType": 0 }
```

- `battleType==1` → `LimitNum = RoomData.PlayerNum`（匹配房兜底）；
- 否则 `LimitNum = JSON.limitNumber` ← **战斗端显示与容量上限的最终来源**。
- `setBattleRaceType`（客户端上报 `{"raceType":…}`）也走这条通道，模式/规则表现由此影响。

> 所以“进入战斗端后可修改的参数”集中在 **TCP 握手之后、连接期内对 method 199 流量/内存的
> 改写**：`limitNumber`（显示容量）、`getConfig` 返回（房参数）、`setBattleRaceType`（模式）。
> 服务端对 `playerNum` / `sectionTime` 大量不校验（KB §12.11/§12.13 实测房间可与战斗端不一致）。
> 本项目 `relay_battle.py`（网络 MITM）与 `risk/proxy`（进程内 sockets）即为此通道的两种截点。

## 3. “幽灵玩家 / 0-16 / 9v8 / 防踢” = 拿票后退房

这正是“不进房“最大用途，机制闭环：

```
joinRoom(roomId)          → 占房间位、拿角色上下文（玩家列表出现你）
startGame                 → callBackStartGame 票据 {ip, port, roomId, sign}
leaveRoom                 → 把你从房间成员表摘掉（房间靠对局/其他人存活）
携带票据启动战斗端(--la)   → BootController 自动直连战斗服 → 进对局
结果：房间列表 0/16，战斗内有第 17 人；不在成员列表 → 踢/投票踢无对象
```

实测对照（KB §12.10–12.13）：房间列表 accessNumber 小于战斗实际人数、房主不在成员表却能
打 9v8，均由此模型解释。为“不在房间直接进战斗”的现网真实形态。

## 4. 官方还有一个纯离线版本（无服务器也可“直接进战斗”）

`TestBattleServer.OnClickConnectOffline()` → `OfflineGameController.InitOfflineData()`：

- 本地自造 `RoomData` / `OnGameinitData` / `OfflineSnapshotSystem`（self=123，武器/职业取自
  `OfflineGameSetting`），**不连任何服务器**；
- `BattleBeginSystem.GameStart` 直接置 `BattleGameState=4`；`OfflineSnapshotSystem` 每帧 +SeqId；
- 启动目录放 `LookSceneDebug.txt` 也会让 `GameController` 强制切到 `OfflineGameController`；
- 附带 F 键飞行、R 键第三人称（`GetPlayerOffes` / `OnGUI`）。
> 这是“不进房间直接进入战斗”的单机侧官方实现路径，可作为本地验证骨架。

## 5. 本机已达 / 未达状态

| 层 | 状态 | 证据 |
|---|---|---|
| 拿票（进房→startGame） | ✅ | `_goal_lobbytest/join_room49_battle.py`，KB §17.1 |
| 直连战斗服握手（loginType=0 Flash） | ✅ 完整 1000/12/3/44/127/1 可保持 | dump_login_methods.py |
| 拉官方战斗端（--la 票据） | ✅ 进程/资源/日志全起 | launch_battle_by_ticket.py，debug.log |
| 官服登录被接受 | ❌ `ReciveLen = 0`（50ms 断连） | KB §17.10 |
| HTTP MITM 改写 method 199 | ❌ scene_tcp_proxy 未让 TCP 改道 | KB §12.14 |
| 进程内 method 199 抓取/改写 | 🔶 截点已定位，待实现 | proxy/version_proxy.c 通道 |

**卡点就一个：官方战斗服要求 nProtect 会话**（与票据、协议、UDP 均无关）。两条出路：
1. 第二个账号走官方启动器正常进局（NP 天然通过），用注入/抓包观察，测防踢只需“双真人”；
2. 继续攻 npgg 会话（`protocol_client/gameguard.py` / `gg_host.py` 已有雏形）。

## 6. 落点索引

| 能力 | 源码/工具 |
|---|---|
| 自动直连入口 | `Assets/Scripts/BootController.cs`、`ConnectToServerUtility.cs` |
| BootConfig 组装 | `protocol_client/battle_bridge.py::encode_boot_config/encode_launch_arg` |
| 票据获取 | `_goal_lobbytest/join_room49_battle.py`、`launch_battle_by_ticket.py` |
| method 199 通道 | `UnityProxyHandler.cs`、`FakeUnityProxyHandler.cs`、`relay_battle.py` |
| 离线进图 | `OfflineGameController.cs`、`OfflineGameSetting.cs`、`TestBattleServer.cs` |
| 幽灵房主验证 | `_goal_lobbytest/probe_ghost_host.py` |
