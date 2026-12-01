# 独立大厅客户端（协议实验）

这个目录用于记录官服登录、大厅和房间协议。当前命令行客户端只做账号登录、区服配置、真实房间搜索、加入房间；不展示仓库、装备、活动，也不修改这些数据。它尚不提供 3D 战斗画面或替代 Unity 战斗端。

## 已在联通二区验证

2026-12-01 使用当前官方配置和用户授权的账号实测：

1. 4399 `ptlogin` 认证后，通过 `play-sid-5` 获取短期大厅入口。
2. 入口设置的 Cookie 可访问 `/s5/lobby_truly.php`，从中取得 `username`、`timestamp`、`sign`、`extParams`、`resurl` 等启动字段。
3. `resurl/config/hall_config.xml` 下发大厅登录服列表；首选端点当时为 `tc-gz-076.4399ssjj3.com:2000`。
4. 大厅帧为 4 字节大端长度 + 1 字节压缩标志 + AMF3 `common.net.APC`。`getUserCharacterState` 返回 `True`，`loginV3` 返回状态 `1`。
5. `getUserDataByLogin` 回包含频道令牌；客户端只取必要令牌和角色 ID，不保存仓库内容。
6. `getRoomChannel` 返回 25 个频道，`searchRoomListAllChannel(2,0,0)` 返回 20 个真实房间。
7. 房间 ID 的频道号为 `int(roomId / 2^38)`。连接该频道下发的 `serverDomain:port`，执行 `enterChannel(token,channelId)` 和 `joinRoom(roomId,"")`，收到 `callBackJoinRoom` 状态 `1`。测试后发送 `leaveRoom`。

以上端点、数量和回包是一次实测结果，运行时始终以当次配置和回包为准。

## 运行

在 `ssjj-tool` 仓库根目录：

```powershell
python -m protocol_client --sid 5 --race-type 2
```

程序会提示输入 4399 账号和密码，不把密码作为命令行参数，也不保存密码。要测试加入一个正在等待且未加锁的房间：

```powershell
python -m protocol_client --sid 5 --race-type 2 --join-first-open
```

可用 `--join-room <房间ID>` 指定刚搜到的房间。`--reuse-capture` 仅供本机协议调试，重用 `captures/lobby_response.bin` 中尚未过期的票据。`captures/` 已被 Git 忽略，其中的入口 URL、HTML、原始回包含短期凭据或个人数据，不应上传或发送。

同一晚短时间内多次重新认证后，4399 `ptlogin` 曾返回未签发登录 Cookie 的通用失败信息；没有给出具体原因。遇到这种情况应停止重复尝试，等官方登录恢复后再获取新票据。已取得的票据仍可用于本机协议复测，直到服务器判定其失效。

`python -m protocol_client.login_probe --sid 5 --capture-response` 单独采集入口页；`python -m protocol_client.lobby_probe --rpc loginV3` 检查大厅登录帧。这两个探针也只把原始数据留在 `captures/`。

## 协议依据

- 大厅帧和 RPC：`D:/code/sjsf/_work/official_preloader_scripts/scripts/lobbyNet/TcpSocket.as`、`login/LoginProtocol.as`。
- 大厅登录参数：`D:/code/sjsf/_work/reverse/official/lobby-full/scripts/lobby/controller/RequireLoginCommand.as`。
- 搜房、频道、进房：同一反编译目录下的 `lobbyNet/logic/ServersLogic.as`、`LobbyLogic.as`、`lobby/logic/RoomLogic.as`。
- 战斗端 `BootConfigData` 与 `LoginData` 字段：本机 `SSJJ.Contract.dll` 的 `ProtoMember` 元数据，以及 `D:/code/sjsf/_work/decomp_ac/ConnectToServerUtility.cs`。

用户提供的 `ssjj-client-shell` 是界面参考。它的频道和房间动作仍沿用 `MockOfficialAdapter`，而其静态“联通二区”区服 ID 写为 `9`；本次官服选区实际使用 `5`。它的战斗桥接使用推测的 UDP 端口，因此不能拿它生成的启动参数当作已验证的官服战斗票据。

后续工具箱可以把本目录作为“本地客户端”入口，与官方启动器并列。实际战斗连接仍需从对局开始回包取得当次 `BootConfigData`，并实现战斗端的 TCP/UDP 状态同步与画面渲染；当前仅验证到加入房间。
