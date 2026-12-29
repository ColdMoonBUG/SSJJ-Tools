# 生死狙击登录、大厅、房间与战斗协议

2026-12-09 离线核对。KB 记录的历史环境为 4399 微端、联通二区、`release_2026_11_10`。本次使用工作区现有的 AS3、战斗端 C#、GameData、已保存的大厅回包和本地测试。各份源码与历史样本的构建版本未全部对齐。

一条普通房主路径是 **平台登录 → 角色与用户资料 → 频道 → 选择模式和地图 → 建房 → 开局分配 → 战斗初始化 → 加载完成 → 回合 → 战报和返回**。大厅成员、房间配置和场内玩家各有自己的状态判据。

| 想查什么 | 入口 |
|---|---|
| 哪个界面发送了 RPC，哪个类接收，代码在哪一行 | [协议索引](SSJJ_PROTOCOL_INDEX.jsonl) |
| 某频道类型和模式允许配置哪些地图、人数和回合 | [房间选项索引](SSJJ_ROOM_OPTIONS.jsonl) |
| 怎样重建索引并校验结果 | [离线脚本](build_protocol_index.py) |
| 以前在哪个区服和客户端上观察到这些行为 | [已有知识库](SSJJ_PROTOCOL_KB.md) |

## 1. 梳理流程

1. **确定动作和成功条件。** “进房”看当前房间和成员表，“取得战斗配置”看战斗端收到房间数据，“进入可玩回合”还需要加载完成和该玩家的持续场内状态。
2. **从界面追到网络边界。** 从视图或控制器追到 Logic 的 `callRemote`，再查 Protocol 的 `registerRPC`。记录连接、方向、线上拼写、包装函数和处理函数。专用频道还要查继承的协议类。
3. **追踪地图和模式的来源。** 按频道类型读取模式、地图、人数和规则四张表。记录主模式、子模式、规则用途及原表行，再跟到建房界面写入的房间对象。
4. **按传输和方向核对战斗编号。** 在 C# 注册器区分 TCP、UDP，跟到 handler 的 `MethodId()` 和 `Handle()`。发送侧另查常量与实际调用。
5. **验证状态转换。** 解码存档回包，仅保留消息名、参数个数和频道汇总。用现有测试验证帧编码和回环建退房，回放房间状态，用项目配置读取器交叉核对全部模式与频道类型组合。
6. **登记证据和空缺。** 源码条目保留文件和行号，配置组保留原表键和组内序号。分别记载声明、实际注册、样本命中、本地测试与历史记录。

下文的 **源码** 表示找到了发送、注册或处理位置，**存档** 表示本次重新解码了已有样本，**本地** 表示本次执行了回归或合成状态回放，**历史** 表示来自 KB 或已有抓包报告。区服在某个条件下实际下发了什么，需要会话证据。

## 2. 平台登录、角色与频道

| 阶段 | 客户端动作 | 接收或成功条件 | 依据 |
|---|---|---|---|
| 平台入口 | 通过 4399 登录入口取得本次大厅页面，读启动参数和大厅配置 | 客户端取得加载预登录模块、选择大厅服务所需的配置 | KB §3，Python `fetch_lobby_page`、`fetch_hall_config`，本地页面解析用例 |
| 角色检查 | 预加载器发送 `getUserCharacterState` | `callbackGetUserCharacterState`。已有角色加载大厅，新角色加载创建角色界面 | AS3 `Mini.onGetUserCharacterState` 两个分支，存档命中回调 |
| 创建角色分支 | 主服务有 `createCharacter` | 注册 `callBackCreateCharacter`。本次样本缺少新号创建闭环 | 源码。当前 Python 登录入口要求已有角色 |
| 大厅登录 | 主连接发送 `loginV3` | `callBackLoginV3` 的成功分支请求 `getUserDataByLogin` | AS3、Python、KB §3。本次 10 个存档中没有单独的登录确认帧 |
| 用户就绪 | `getUserDataByLogin` | `callBackGetUserDataByLogin` 下发用户资料，供当前会话进入频道 | 源码及存档 `user_bootstrap.bin` |
| 频道列表 | 主连接发送 `getRoomChannel` | `callChannelList` 的首项是频道数组，第二项供客户端补充各频道好友数 | 源码及存档。实际解出 25 个频道、13 种 `allowedRoomTypeId` |
| 进入频道 | 主连接 `channelAvaliable`，可用后在独立频道连接上发送 `enterChannel` | 主连接接收 `onChannelAvaliable`，普通频道注册的成功消息为 `callEnterChannelSuccess` | 源码、KB §3、本地回环。`Avaliable` 保留源码拼写 |
| 会话维护 | 心跳名可配置，默认 `heartBeat`。背包、装备和角色操作使用大厅主连接 | 例如 `selectBag → onSelectBag`、`equip → onEquip`。频道房间推送可同时到达 | AS3、Python。频道断开后的状态清理和重取房间列表已做本地测试 |

普通频道线上名称 `callEnterChannelSuccess` 绑定到 AS3 函数 `callbackEnterChannelSuccess`。角色阵营切换则有一处兼容性差异。AS3 注册名为 `callBackAvatarChanged`，Python 等待 `callbackAvatarChanged`，其 `_await` 按大小写精确匹配。如果服务端按注册名返回，Python 会错过这条回调。现有存档缺少该消息，线上表现待确认。[预登录分支](../_analysis/preloader_src/scripts/Mini.as#L692) · [大厅注册表](../_analysis/lobby_src/scripts/lobbyNet/protocol/ServersProtocol.as#L469) · [普通频道注册表](../_analysis/lobby_src/scripts/lobbyNet/protocol/LobbyProtocol.as#L22) · [本地等待逻辑](../ssjj-tool/protocol_client/session.py#L138)

## 3. 选择模式、地图、人数与规则

普通建房界面的 `onModeChange` 在本地刷新地图、人数、规则类型和目标值。`onMapChange` 更新地图介绍与图标。点击确认后，`CreateRoomMediator.createRoom` 才把当前选择写入 `RoomInfo` 并发出 `createRoom`。房内改设置走 `updateRoom`。搜房的地图筛选、专用匹配频道的模式选择各有自己的 RPC。[模式切换](../_analysis/lobby_src/scripts/lobby/view/roomlist/createroom/CreateRoomMediator.as#L476) · [地图选择](../_analysis/lobby_src/scripts/lobby/view/roomlist/createroom/CreateRoomMediator.as#L648) · [建房提交](../_analysis/lobby_src/scripts/lobby/view/roomlist/createroom/CreateRoomMediator.as#L388) · [房内提交](../_analysis/lobby_src/scripts/lobby/view/room/RoomInfoMediator.as#L618)

| 按顺序读取 | 查找键 | 结果 / 提交字段 |
|---|---|---|
| 当前频道与 `channelRule.json` | 频道实例 `id` 用于进频道，`allowedRoomTypeId` 用于查配置 | 当前类型的模式选项。AS3 中名为 `currentChannelID` 的 getter 返回房间类型 ID |
| 主模式与子模式 | 选中的模式条目及所属主模式 | 分别保存为 `raceType`、`subRaceType`。例如主模式 4“特殊战”、子模式 44“手雷战”，子模式有自己的地图列表 |
| `channel_map_sort.json` | 配置模式 ID × 频道类型 | `sceneId` 的候选集。UI 另查地图对象并执行显示过滤，地图 XML 提供名称 |
| `channel_roomMember.json` | 配置模式 ID × 频道类型 | 候选人数及默认人数。建房提交 `limitNumber`，约战界面另有编队人数分支 |
| `channel_roomRule.json` | 配置模式 ID × 频道类型 × `dataType` × `ruleType` | `ruleType` 和对应的 `ruleValue`。普通、约战、复活等选择器分别取值 |

**爆破战实例。** 普通频道类型 1、爆破战 2 的地图表有 20 张图，含 1“沙漠Ⅱ”、914“军工厂2”、921“沙漠2025”。人数候选为 2、4、8、10、12、16。回合规则 `ruleType=3` 下，普通组 `dataType=0` 为 7、9、11、13，约战组 `dataType=1` 为 10、14。界面还读取频道的 `promiseToFightFlag`。同样的爆破战在频道类型 4 只有 3 张配置图，回合候选为 7。合并不同用途的组会高估单个界面的选项。[频道类型与约战标记](../_analysis/lobby_src/scripts/lobby/model/ChannelsProxy.as#L116) · [规则分组](../_analysis/lobby_src/scripts/lobby/model/GameConfigProxy.as#L250) · [地图列表构造](../_analysis/lobby_src/scripts/lobby/model/MapProxy.as#L556)

四张表的全部配置组均已导出。地图表含 **1,517 个不同的模式与地图组合**，涉及 212 个配置模式和 238 个地图 ID。选项索引另保留 XML 的 527 条模式定义（508 个不同 ID）和 269 条地图名称。地图配置引用的 ID 中有 74 个在这份 XML 中没有名称，索引保留了这些 ID。[房间选项索引](SSJJ_ROOM_OPTIONS.jsonl)

## 4. 搜房、建房和房内生命周期

普通频道的 `LobbyLogic` 有 **14 个不同的发送名**，`LobbyProtocol` 有 **39 个不同的接收注册名**。两者均已按文件完整列入索引。普通房、排位队伍和跨服房分别记录。

| 玩家动作 | 发送 / 所在连接 | 返回、推送及状态判据 |
|---|---|---|
| 看房间列表 | `roomList`，频道 | `callBackShowRoomList` 提供列表。`callBackAddRoom`、`callBackChangeRoomData`、`callBackDeleteRoom` 维护增量 |
| 跨频道搜房 | `searchRoomListAllChannel`，主连接 | `onSearchRoomListAllChannel` 给出结果。筛选项含模式、子模式和地图。选中结果后还要进入目标频道并加入房间 |
| 建房 | `createRoom`，频道，携带一个 `bean.RoomInfo` | 成功后共用 `callBackJoinRoom`，读取结果、当前房间和成员表。建房拒绝看 `callBackCanNotCreateRoom` |
| 加入已有房 | `joinRoom`，频道 | 用 `callBackJoinRoom` 的成功标志和房间身份确认。已关闭、已满或不满足入房条件有单独回调 |
| 快速加入 | `fastJoinRoom`，频道，带模式、子模式、地图及 PVE 等级选项 | 无匹配可回 `callBackFastJoinRoomIsFail`。客户端派发 `CREATE_ROOM_DEFAULT_SET`。模式非零时，命令组装配置并另发 `createRoom`，模式为零时直接返回 |
| 房主调整设置 | `updateRoom`，频道，携带更新后的房间对象 | 房内看 `callBackRefreshCurrentRoom`，列表看 `callBackChangeRoomData`。以新快照中的模式、地图和规则值确认生效 |
| 换队或观战 | `changeTeam`、`changeGameToObserver`，频道 | `callBackChangeTeam`、`callBackChangeGameToObserver` 反映成员的队伍或席位 |
| 邀请与成员变动 | `inviteJoinRoom`、`batchInviteJoinRoom`。房主管理成员有 `kickUser` | 邀请、成员加入、离开和移除各有推送。成员表通过 `callBackUserJoin`、`callBackUserLeave`、`callBackRefreshUser` 等刷新 |
| 准备或开始 | `startGame`，频道。部分生化模式先走 `syncBattleBioEquip` | 准备看 `callBackRefreshUserStatus`，开局分配看 `callBackStartGame`，失败看 `callBackStartGameFail`。普通成员准备后可以继续等待房主 |
| 结束或离房 | 战后推送。主动离开用 `leaveRoom` | `callBackBattleEnd` 处理战报或返回大厅，`callBackRefreshUserEndGame` 刷新成员状态，`callBackLeaveRoom` 清理本地房间 |

本地回环在沙漠Ⅱ、军工厂2、沙漠2025 依次完成建房、读取房间状态和退房。出站对象与 AS3 的 **31 个公开字段**对齐。创建时提交的人数、回包里的参战上限和总席位要分别读取。16 个参战席加 2 个观战席时，列表回包的总席位可为 18，普通大厅人数栏的分母仍为 16。KB §8 给出了建房错误的显示语义，人数对应 2004，模式对应 2005/2006，地图对应 2007，规则对应 2008/2009。[房间对象](../_analysis/lobby_src/scripts/lobby/model/remoteobj/RoomInfo.as) · [普通大厅人数栏](../_analysis/lobby_src/scripts/lobby/model/RoomsProxy.as#L305) · [普通房间逻辑](../_analysis/lobby_src/scripts/lobbyNet/logic/LobbyLogic.as#L194) · [快速加入失败后的命令](../_analysis/lobby_src/scripts/lobby/controller/CreateRoomByQuilStartGameSettingCommand.as#L23) · [回环用例](../ssjj-tool/tests/test_room_alignment.py#L320)

**其他入口。** 排位有 `createRaceRoom`、`joinRaceRoom`、`startRaceMatch` 和队伍状态推送。专用频道有 `createChannelTeam`、`changePrepareStatus` 等，强袭匹配有独立的 `choiceRaceTypeAndLevel → callbackChoiceRaceTypeAndLevel`。跨服的 `GRoomLogic` 复用多种同名房间操作，索引保留了独立来源文件。RPG、节日、生化、队伍、聊天、背包、角色、任务和排行等旁支也可按模块或名称查找。各区服的开放情况需要对应会话证据。[专用频道源码](../_analysis/lobby_src/scripts/lobbyNet/channelLogic) · [跨服房间源码](../_analysis/lobby_src/scripts/globalRoom/net/GRoomLogic.as) · [协议索引](SSJJ_PROTOCOL_INDEX.jsonl)

## 5. 从开局分配到可玩回合

大厅 TCP 帧使用带压缩标志的 AMF3 APC，业务层读 `functionName` 和 `parameters`。战斗 TCP 使用长度帧和 protobuf APC，按方向和方法编号识别。战斗 UDP 有独立注册器。启动进程、大厅桥接、战斗服下发数据分别记账。[大厅帧读写](../_analysis/lobby_src/scripts/lobbyNet/TcpSocket.as#L193) · [战斗帧编码](../ssjj-tool/protocol_client/codec.py) · [启动与大厅桥接](../ssjj-tool/protocol_client/battle_bridge.py)

| 检查点 | 消息或证据 | 可确认的状态 |
|---|---|---|
| 已分配战斗 | 频道 `callBackStartGame`。本地客户端另有主连接 `loginBattle → callbackLoginBattle` | 大厅已返回本局分配。启动配置可以用本局资料构造 |
| 收到战斗登录回复 | 战斗 TCP 上行 `2 Login`，下行 `1 CallbackLogin` | 按回复结果确认该阶段。大厅成员身份单独检查 |
| 已取得房间配置 | 下行 `12 RoomData`，由 `CallBackRoomDataHandler` 消费 | 可与大厅的模式、子模式、地图、胜利条件、目标值和人数交叉核对 |
| 已开始加载 | 下行 `3 OnGameInit`、`44 GameServerSetup`、`127 NeedLoadResource`。历史报告中还有 `1000 TcpConnectionId` | 战斗端取得初始化、设置或资源数据。不同分支的消息集合和顺序可能不同 |
| 客户端报告加载完成 | 上行 TCP `3 LoadingSuccess` | `BattleLoadingManager.cs` 有实际发送点。同样的编号 3 在下行走 `OnGameinitDataHandler` |
| 出现玩家和回合状态 | 下行 `232 PlayerLoginOnInitData`、`9 PlayerLogin`、`13 StartNewSection`，另有 UDP 快照处理器 | 历史正常客户端记录包含玩家初始化与回合开始。确认指定玩家实际可玩，还需在同一会话关联该玩家和持续的场内状态 |
| 结算与返回 | 下行 `5 Win` 有战斗端处理器，大厅另处理 `callBackBattleEnd`、连续战斗结束和成员状态刷新 | 分别确认对局结束、战报出现、返回大厅或回到房间等待 |

接收方向按 `PacketHandlerInitSystem.cs` 实际调用的 `AddTcpHandler` / `AddUdpHandler` 核对。例如下行 TCP 1 走登录回复，UDP 1 走快照。常量类按接收端命名，`ClientTcpMethod.cs` 对应客户端接收方向，`ServerTcpMethod.cs` 对应客户端发送方向。每个已列接收项都有注册行和处理类所在文件。外部源码根为 `D:\code\sjsf\_work\reverse\official`，其中 `source/SSJJ.BattleLoading/BattleLoadingManager.cs` 第 361 行可复核加载完成的发送点。历史帧序取自 `D:\code\sjsf\_work\进图初始化协议.md` 第一节。[战斗消息索引](SSJJ_PROTOCOL_INDEX.jsonl)

## 6. 执行结果与待核对项

| 执行项 | 2026-12-09 结果 | 统计口径 |
|---|---|---|
| 大厅源码盘点 | 8 个源码目录，39 个含具名调用或注册的文件，2,171 个字面量位置。跨文件按方向去重有 978 个发送名、1,111 个接收名 | 查找 `callRemote`、`registerRPC` 的直接字符串。继承、变量转发和可配置名称需另读调用链 |
| 大厅业务索引 | 1,783 条“源码文件 × 方向 × 名称”记录，含 839 条发送、944 条接收。其中 667 条能直接定位到视图或控制器调用 | 通用主服按流程、界面调用和业务事件选取明细，模块统计保留全部具名调用数。同一名称在不同连接可有多条 |
| 本地客户端对照 | 71 个发送、等待或推送处理位置 | 取当前 `LobbySession` 普通会话方法中的字符串。`as3LiteralInDirection` 表示在该方向查到了同名 AS3 字面量 |
| 大厅存档 | 10 个已去帧的 AMF3 回包均解码成功，共 8 个消息名 | 有角色状态、用户资料、频道列表、大厅配置和异步推送。频道列表有 2 个顶层参数。公告推送重复出现，不能仅凭文件序号推导请求与响应的配对 |
| 战斗源码盘点 | TCP 接收常量 289 个（288 个不同编号），TCP 发送常量 105 个，UDP 发送常量 4 个。注册器有 260 处 TCP 和 2 处 UDP 直接注册 | 业务索引详列 255 个接收处理器（253 TCP、2 UDP）及 20 个上行流程或菜单常量。上行常量本身只算声明证据 |
| 配置核对 | 43 行频道配置，242 组地图、222 组人数、244 组规则 | 对 215 个配置模式 × 43 个频道类型共 **9,245 个组合**，与 `OfficialRoomRules` 分别比较地图、人数、按规则类型汇总的值，全部一致。包括空组合，导出另保留 `dataType` |
| 项目回归 | **14 项通过，13 个子测试通过，33 项未选** | 两个测试文件中的正常流程选集。覆盖页面与大厅配置解析、频道重连、房间字段、建退房、地图规则、战斗帧和启动配置往返 |
| 房间状态回放 | **9 个合成回调步骤通过** | 入房、成员加入、换图快照、换队、准备、转为对局中、战后清除准备、成员离开、离房。验证对象为本地状态处理器 |

按方向跨文件去重后，业务明细覆盖盘点所得 978 个发送名中的 815 个、1,111 个接收名中的 900 个。其余名称保留在源模块的统计范围内，未逐条归入业务流程。查询索引时，`lobby_rpc` 是 AS3 发送或注册位置，`python_session` 是工具端发送、等待或处理位置，`archived_receive` 才是本次从存档中读到的消息。`battle_receive` 的 `registrationLine` 指向战斗注册器，`methodLine` 指向对应处理类。

**待核对的证据**

1. 本次没有新发起官服登录或对局。KB §17 的一组观察止于大厅成员、战斗分配和 `RoomData`，另一次 Unity 启动记录出现连接关闭。服务端关闭连接的原因及该版本的完整可玩闭环，仍缺同一次正常会话的证据。历史进图报告引用的两份原始 pcapng 在所查本地目录未找到，战斗帧序按历史报告引用。
2. `RoomData` 的部分线上字段编号只有样本支持。KB 的地图 921 样本支持将字段 2 解释为场景。字段 11 与目标值在若干样本中同值，其跨版本含义仍待独立证据。
3. 两份索引描述当前快照。动态名称、服务端内部消息、未开放活动、其他区服和构建的运行覆盖仍未知。后续取得同版本正常会话的脱敏记录时，按连接、方向、名称或 ID、前后状态补证。

### 6.1 自定义房人数和跨模式地图的存档核查

2026-12-09 离线复核了两份 12 月 8 日的大厅列表，合计 428 条记录，按频道和房间内部标识去重为 424 个房间。逐条读取原始列表字段，频道类型取自同日存档 `channels_dump.json`，其中 284 条自带频道类型的记录均与之吻合。用本地 GameData 原表及房间选项索引分别核对。地图按频道类型及有效模式精确查表，有子模式的 75 条记录全部按子模式检查。

| 存档（均在 `_goal_lobbytest/`） | 记录 | 列表参战数超过参战上限 | 入房数超过总席位 | 参战上限不在配置中 | 地图不在有效模式配置中 |
|---|---:|---:|---:|---:|---:|
| `rooms_full.json` | 284 | 0 | 0 | 0 | 0 |
| `rooms_ch74_82.json` | 144 | 0 | 0 | 0 | 0 |

**人数。** 大厅的参战人数栏读取 `battleNumber / gameLimitNumber`。入房总数与总席位用 `accessNumber / limitNumber` 比较。样本中总席位为 18 的 140 条记录全部开启观战，参战上限均为 16。最高参战数是 26，共两条记录，分别为次元异变的 26/28 和变异追逐的 26/32。两份存档中的 52 条普通爆破记录，参战上限和参战数都未超过 16。大厅列表只反映采样时刻的房间状态。[普通列表人数栏](../_analysis/lobby_src/scripts/lobby/model/RoomsProxy.as#L305) · [搜房结果人数栏](../_analysis/lobby_src/scripts/lobby/model/SearchRoomProxy.as#L125)

**地图。** 频道类型 1 的存档里，沙漠2025（921）出现在爆破战、经典团战、终极变异、次元异变四种模式下，四组都能直接命中地图配置。建房菜单还会过滤当前可展示的地图。核实玩家报告时，需把同一局实际加载的地图与对应版本、频道类型、主模式及子模式对齐。[地图选择器](../_analysis/lobby_src/scripts/lobby/view/roomlist/createroom/CreateRoomMediator.as#L480)

**仍待核实的个案。** KB §12.8 记有“跨高 6 房”计分板标称 16、现场涌入 50 多人的观察。两份列表中，名称含“跨服高手”的两个频道都出现过展示号 6，记录中的参战上限分别为 24 和 8。现场记载缺少可关联到同一局的内部标识与同一时刻的参战名单，仅凭展示号无法核实该次事件。若同一时刻的计分板能确认超过标称上限的独立非观战玩家，可据此认定该局发生超员；人数的最终上界仍需另外证明。

## 7. 重跑和查询

在仓库根目录使用 Python 3.12。脚本默认读取 KB 引用的 `D:\code\sjsf\_work\reverse\official`。快照位于其他位置时，生成和校验两条命令都可传 `--official-root <目录>`。重建还需要工作区的 `_analysis` 源码。复现 10 个存档结果需要原有回包文件。

```powershell
python docs/build_protocol_index.py
python docs/build_protocol_index.py --check
```

查询线上名称时保留连接来源。第一个查询分别显示普通房间与跨服房间的同名发送位置。第二个查询显示爆破战在频道类型 1 的普通及约战回合配置。

```powershell
$rpc = Get-Content docs/SSJJ_PROTOCOL_INDEX.jsonl -Encoding utf8 |
    ForEach-Object { ConvertFrom-Json -InputObject $_ }
$rpc | Where-Object { $_.kind -eq 'lobby_rpc' -and $_.direction -eq 'C>S' -and $_.name -ceq 'createRoom' } |
    Select-Object file, lines, wrappers

$options = Get-Content docs/SSJJ_ROOM_OPTIONS.jsonl -Encoding utf8 |
    ForEach-Object { ConvertFrom-Json -InputObject $_ }
$options | Where-Object { $_.kind -eq 'rule_set' -and 2 -in $_.modes -and 1 -in $_.channelTypes -and $_.ruleType -eq 3 } |
    Select-Object key, index, dataType, values
```

本次回归选集可用以下命令复跑。

```powershell
$cases = @(
    'lobby_apc_and_duplicate_flashvars', 'hall_config_xml_and_warehouse_hydration',
    'closed_channel_is_forgotten_before_next_room_request', 'room_list_reconnects_after_stale_channel_send',
    'own_room_team_push_updates_lobby_profile', 'official_room_16p_observer_and_mode_map_mapping',
    'room_info_schema_matches_decompiled_as3_bean', 'create_room_serializes_exact_31_room_info_fields_and_roundtrips_amf3',
    'can_not_create_room_error_codes_2001_to_2013', 'channel_map_sort_eliminates_914_921_false_positives',
    'bomb_family_round_rules_max_14_and_never_20', 'controlled_mode2_whitelist_create_and_leave_over_amf3_socket',
    'battle_frame_matches_recorded_wire_sample', 'boot_config_protobuf_and_base62_roundtrip'
)
Push-Location ssjj-tool
try {
    python -m pytest -q -ra --tb=short tests/test_protocol_client.py tests/test_room_alignment.py -k ($cases -join ' or ')
} finally {
    Pop-Location
}
```
