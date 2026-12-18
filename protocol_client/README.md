# 独立大厅客户端（协议实验）

这个目录包含官服登录、仓库、频道、房间和战斗票据的协议实现，以及本地网页大厅。工具箱的「本地客户端」入口启动 `ui_server`；页面上的账号、背包、角色、频道和房间来自当次官服回包。进入对局时仍拉起本机 Unity 战斗端，不自行渲染 3D 画面。角色页可切换官服角色背包，并通过 `equipRootAvatar` 装备已拥有角色。

工具箱源码运行可使用 `python -m protocol_client.ui_server --auto-login-profile --sid 5`。仅查看本机抓包快照时可用 `python -m protocol_client.ui_server --replay-capture`，此模式不会连接官服或修改装备。工具箱打包版通过 `--local-client-ui` 子进程入口运行；工具箱中的账号、密码、区服经子进程标准输入传入，登录成功后才打开大厅。凭据不写入命令行；登录失败会直接在工具箱显示原因。

同一账号只允许一个新版本地大厅实例。`%LOCALAPPDATA%/ssjj-toolbox/local_client_protocol.log` 记录大厅与 Stage-1 连接事件，不含原始回包或登录凭据；进局断线时可将其与战斗端 `debug.log` 的时间对齐。

武器槽位来自随包的 `weapon_slots.json`，它由 `_work/all_weapons.json` 的物品 ID/代码名与 `SSJJ-Server/Data/Tables/Weapon.json` 的 `Weapon.Name/WeaponType` 对齐生成；重建命令是 `python -m protocol_client.generate_weapon_slots D:/code/sjsf`。旧大厅导出的 `categoryName` 是商店分组，不能用来判断背包槽位。

仓库品质来自随包的 `weapon_speciality.json`，从官服大厅 `GameData` 导出的 `_work/all_weapons.json` 的 `weaponType` 生成，重建命令是 `python -m protocol_client.generate_weapon_speciality D:/code/sjsf`。筛选顺序和数值按官服 `WeaponStorageListMediator.as`：传说品质(8)、黄金（NEW）(6)、黄金品质(2)、英雄品质(1)、卓越品质(3)、其它品质(0/4/5/7/9)。

## GameGuard 心跳（method=234）

战斗服在开局约 90 秒会向 Stage-1 下发 `method=234`（nProtect CSAuth3），60 秒内没有合法应答就断链
（实测 153 秒）。应答由本机 `GameMon64.des` 完成，独立客户端没有 GameGuard 会话时无法应答。
解析、取证与对抗开关见 `gameguard.py`、`gg_host.py`，完整链路和实验矩阵见
`../docs/gameguard-234.md`。进局前建议先跑一次
`python -m protocol_client.gg_host status` 确认 `npggsvc` / `GameMon64.des` 状态。

## 已在联通二区验证

2026-12-01 使用当前官方配置和用户授权的账号实测：

1. 4399 `ptlogin` 认证后，通过 `play-sid-5` 获取短期大厅入口。
2. 入口设置的 Cookie 可访问 `/s5/lobby_truly.php`，从中取得 `username`、`timestamp`、`sign`、`extParams`、`resurl` 等启动字段。
3. `resurl/config/hall_config.xml` 下发大厅登录服列表；首选端点当时为 `tc-gz-076.4399ssjj3.com:2000`。
4. 大厅帧为 4 字节大端长度 + 1 字节压缩标志 + AMF3 `common.net.APC`。`getUserCharacterState` 返回 `True`，`loginV3` 返回状态 `1`。
5. `getUserDataByLogin` 回包含频道令牌和仓库数据；本地大厅用回包构建背包与角色视图，原始抓包只保存在被 Git 忽略的本机 `captures/`。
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

打包脚本会在 `D:/code/sjsf` 存在时，将该目录里的大厅图片和目录数据收进 EXE。可用 `SSJJ_LOBBY_SOURCE` 环境变量改成其他私服源码目录；若资源缺失，客户端仍能显示官服数据，但部分图片为空。战斗启动路径由 `battle_bridge.py` 处理，需按实际游戏版本和回包复测。
