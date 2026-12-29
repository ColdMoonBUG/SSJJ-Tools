# 生死狙击 4399 大厅 / 战斗协议逆向知识库

> 用途：把本项目已逆向、已实测的协议与配置整理成可交接知识库，让新的 AI/开发者能快速上手，**不重复踩坑**。
> 适用目标：4399 微端《生死狙击》，联通二区（sid=5），客户端版本 `release_2026_11_10`。
> 维护原则：只写**实测过**或**源码可证**的内容；推断必须标注「推断」。

---

## 0. 读者须知

- 本文所有「官服实测」均使用测试账号在联通二区完成，请求均为**合法参数 + 建完即退**，未修改服务端。
- 凭据不入库：账号 `29917423`，密码请通过环境变量 `SSJJ_PASS` 或工具箱 `quick_login`（DPAPI 加密存储）提供，**不要把明文密码写进任何文件/日志**。
- 本文档的结论有明确边界：**4399 联通二区 + 普通账号（accountTag=0）**。换区服/换平台/换账号类型，结论可能不同。

---

## 1. 代码与数据地图

| 路径 | 作用 |
|---|---|
| `ssjj-tool/protocol_client/session.py` | 大厅协议客户端（登录、频道、建房、startGame、战斗票据） |
| `ssjj-tool/protocol_client/amf3.py` | AMF3 编解码（APC 信封） |
| `ssjj-tool/protocol_client/codec.py` | Base62 启动参数、战斗 TCP 帧、protobuf 字段编解码 |
| `ssjj-tool/protocol_client/lobby_probe.py` | 读帧、flashvars 解析、端点解析 |
| `ssjj-tool/protocol_client/battle_bridge.py` | 战斗端启动、BootConfig、Stage-1 预登录 |
| `ssjj-tool/protocol_client/room_rules.py` | 基于官方 `gamedata` 的只读规则索引与房间列表字段审计 |
| `ssjj-tool/protocol_client/room_source_model.py` | 5 层房间参数来源模型、12 条机制假设与只读可达性探针 |
| `ssjj-tool/tests/test_room_alignment.py` | 31 字段对齐、2001–2013 错误码、5 维度边界与本地严格实例回归测试 |
| `ssjj-tool/scripts/create_custom_room.py` | 一键建房（观察错误码用） |
| `_goal_lobbytest/*.py` | 各类实验脚本（建房/改房/战斗层对照/多端点等） |
| `D:\code\sjsf\_work\reverse\official\gamedata\` | 官方 GameData 表（JSON） |
| `D:\code\sjsf\_work\reverse\official\config\` | `map_*.xml`（旧地图表）、`gamemode_*.xml`（模式定义） |
| `D:\code\sjsf\_work\进图初始化协议.md` | 战斗服进图协议抓包规格书 |
| `D:\code\sjsf\_work\legacy\clean_lobby\i18n.txt` | 错误码文案（ERRORCODE_2001..2013） |
| `ssjj-tool/protocol_client/official_names.json` | 官方模式/地图/物品名称表 |

> 注意：`map_*.xml` 的 `<type>` 是**旧表**，与线上不一致；权威是 `gamedata/channel_map_sort.json`。

---

## 2. 传输层与编码

### 2.1 大厅帧

```
+--------+--------+---------------------------+
| len:4B | flag:1B| AMF3 APC                  |
| big-end| 0=raw  | { functionName, parameters}|
+--------+--------+---------------------------+
```

- `len` 包含 flag 字节（`len = 1 + len(APC)`）。
- 发送：`struct.pack(">I", len(pkt)+1) + b"\x00" + pkt`
- 接收：读 4B 长度 → 读 `len` 字节 → 首字节 flag（0=原始，1=zlib）→ 其余交给 AMF3 解码。
- APC 结构：`{"$class":"common.net.APC", "functionName": str, "parameters": list}`。

### 2.2 战斗 TCP 帧

```
+--------+--------------------------------------+
| len:4B | APC protobuf {1: methodId, 2: content}|
| big-end|                                      |
+--------+--------------------------------------+
```

- 无 flag 字节（与大厅不同）。
- 客户端登录用 `method 2`（LoginData），服务端回 `method 1/12/3/44/127` 等。

### 2.3 Base62 启动参数

- 战斗端 `--la` 是 Base62 编码的 BootConfig（`codec.base62_encode/decode`）。
- 字母表 `A-Za-z0-9`，61/62/63 用 `9A/9B/9C` 转义。

---

## 3. 大厅登录链路（实测）

```
1. 4399 ptlogin 认证 → 拿 Uauth → 打开 play-sid-5 入口 → 落 to cdn.../s5/lobby_truly.php
2. 解析页面 flashvars（username/timestamp/sign/extParams/resurl/isadult/serverId...）
3. TCP 连接大厅服（hall_config <servers> 第一个可用端点，通常 :2000）
4. getUserCharacterState [username, timestamp, isadult, sign, extra]
   ← callbackGetUserCharacterState [True]
5. loginV3 [username, isadult, timestamp, sign, 1, extra, ""]
   ← callBackLoginV3 [1]
6. getUserDataByLogin []
   ← callBackGetUserDataByLogin [UserInfo]      # UserInfo.token = 频道 token
7. getRoomChannel []
   ← callChannelList [[ChannelInfo...]]          # 25 个频道
8. channelAvaliable [channelId]
   ← onChannelAvaliable [channelId, 1]
9. 连接该频道的 serverDomain:port（独立 socket）
10. enterChannel [token, channelId]
    ← callEnterChannelSuccess [1, channelId]
```

关键点：
- `loginV3` 的 `param5`（登录类型）**不是**可随意改的开关：改 1/2/3 都会回 `callBackLoginV3 [-3]`（签名/参数不匹配），说明服务端校验该字段与票据一致。
- 频道 token 来自 `UserInfo.token`，不是页面里的 sign。

---

## 4. 大厅 RPC 与校验语义

| RPC | 连接 | 作用 | 校验 |
|---|---|---|---|
| `getUserCharacterState` | 主服 | 角色状态检查 | — |
| `loginV3` | 主服 | 登录 | 票据/登录类型 |
| `getUserDataByLogin` | 主服 | 取用户数据+频道 token | — |
| `getRoomChannel` | 主服 | 频道列表 | — |
| `channelAvaliable` | 主服 | 频道可用性 | — |
| `enterChannel` | 频道服 | 进频道 | token/channelId |
| `createRoom` | 频道服 | 建房 | **名称/密码/模式/人数/地图/规则 全查** |
| `updateRoom` | 频道服 | 改房（房主） | **同一套校验；非法静默忽略** |
| `roomList` | 频道服 | 房间列表 | — |
| `joinRoom` | 频道服 | 进房 | 存在/密码/满员/黑名单 |
| `fastJoinRoom` | 频道服 | 快速进房 | 只找已有房，无匹配**不代建** |
| `startGame` | 频道服 | 开局 → `callBackStartGame` 票据 | 房主/就绪 |
| `leaveRoom` | 频道服 | 退房 | — |
| `createRaceRoom` | 主服 | 排位/天梯组队容器（无参、4 字段、不进大厅列表） | 不查模式/地图 |
| `getGlobalRoomChannel` | 主服 | 跨服(groom)频道 | 本服未开放 |
| `updateRoom`(groom) | 跨服独立连接 | 跨服房 | 同套错误码 |

---

## 5. 建房参数模型：`bean.RoomInfo`（31 字段）

```
roomId, roomDisplayId, roomName, password,
raceType, subRaceType, ruleType, ruleValue, limitNumber, sceneId,
status, reLiveTime,
createCharacterId, createCharVipLv, isGmCreated, onlyGMJoinObserver, createCharName,
accessNumber, battleNumber, isJoin, observerFlag, quickStartFlag,
gameStatus, gameLimitNumber, mateBoomHurtInvalid, botLevel, botWeapon,
bagDataWeaponSlotScore, customizeWeaponIndexList, customizeWeaponRoundNum,
isUnlimitedSpeed
```

服务端回包（`callBackJoinRoom` 的 RoomInfo）会额外带：`gmCreated`、`keepOn`、`isMatchRoom`、`battleTeamName`、`isRemoveRoom` 等字段。
**注意**：客户端字段名 `isGmCreated` ≠ 服务端回包字段名 `gmCreated`；两者都试过，服务端按账号判定，客户端传值被忽略。

### 5.1 校验顺序（实测推断）

```
名称/密码(2001-2003) → 模式/子模式(2006/2005) → 人数(2004) → 地图(2007) → 规则类型/值(2008/2009) → 扩展(2010-2013)
```

### 5.2 合法参数示例（爆破 × 变异系沙漠图）

```json
{
  "raceType": 2, "subRaceType": 0, "sceneId": 921,
  "ruleType": 3, "ruleValue": 14, "limitNumber": 16,
  "channelId": 74, "observerFlag": false, "password": ""
}
```
- `ruleValue` 合法集：`7/9/10/11/13/14`（`14` 需约战回合组，实测 `ch=74` 可建）。
- `limitNumber`：`2/4/8/10/12/16`。
- 921=沙漠2025、919=街区2024、914=军工厂2、40=暴力街区、18=核武基地、1=沙漠Ⅱ 等，**同时支持爆破与变异系模式**。

---

## 6. 权威配置表语义

| 表 | 作用 | 关键结构 |
|---|---|---|
| `channelRule.json` | 频道类型 → 允许的模式 | `{id: {mode:"2|3|...", channelTypeName}}` |
| `channel_map_sort.json` | 模式 × 频道类型 → 地图白名单 | `{type: 模式, datas:[{map:"921|919|...", channelType:"1|..."}]}` |
| `channel_roomMember.json` | 模式 → 人数白名单 | `{type: 模式, datas:[{member:"2|4|...", channelType, base}]}` |
| `channel_roomRule.json` | 模式 → 规则类型/可选值 | `{type: 模式, datas:[{ruleType, rules:{...number}, channelType}]}` |
| `weapon_customize.json` | 自定义武器房（禁用武器/有效局数） | `{raceType, channel:"214", needItemId:1087, roundNum:10, weaponGroup, weaponNum}` |
| `gamemode_*.xml` | 模式定义（名称/默认房名/默认规则） | `<mode id name parentId><rule id target/>` |
| `race_map.json` | 排位对局默认规则 | 按 raceType 给 ruleType/ruleValue/defaultScene |
| `roomRule.json` / `roomRule_client.json` | 规则类型定义（杀敌/时间/回合/难度/复活） | 仅展示/辅助，非服务端校验依据 |
| `hallModeRule.json` | 大厅模式分组 | 展示用 |

### 6.1 规则类型语义（`ruleType`）

| ruleType | 含义 | 典型值 |
|---|---|---|
| 0 | 复活秒数 / 难度 | 1/2/3/5/10 |
| 1 | 杀敌数 | 10/20/30/40/50/100/150/200 |
| 2 | 竞赛时间（分钟） | 5/8/10/12 |
| 3 | 回合数 | 1/3/5/7/9/10/11/13/14/15 |
| 4 | 模式难度（PVE） | 1/2/3 |

**重要**：`20` 只出现在 `ruleType=1`（杀敌数）与「20人」人数规则里；**全服 `ruleType=3` 没有任何 20 回合**。

### 6.2 线上 CDN `GameData_*.bin` 核对与双表差异（实测）

- **CDN 解包公式**（见 `D:\code\sjsf\_work\official_lobby.py`）：对 `encode="true"` 的 `GameData_*.bin`，每 1024 字节在偏移 `+91` 处与 `b"3.1415"[5 - block % 6]` 异或，再做 `zlib.decompress(zlib.decompress(payload[2:], -15))` 后交给 `amf3.Decoder` 解码。
- **线上同步验证**：实测解包联通二区 CDN 当前 `GameData_f0918a37034d119ab8547093a2ebe029.bin`（439 表），其中 `channelRule`（43）、`channel_map_sort`（212）、`channel_roomMember`（203）、`channel_roomRule`（209）与本地 `D:\code\sjsf\_work\reverse\official\gamedata\` **100% 逐项一致**。
- **双表差异**：`channel_map_sort.json`（1517 对）与 `map_*.xml <type>`（1420 对）交集 962、对称差 **1013 条**（不含 `mode=2000` 为 752 条）。`914`（军工厂2）与 `921`（沙漠2025）仅在 `channel_map_sort` 中挂有模式 `3` / `44`，这是此前按 `map_*.xml` 误判“线上存在跨模式房”的根因。

### 6.3 爆破家族规则与联通二区频道类型分布（实测）

| 模式 | `ruleType=3` 合法回合 | 变异系沙漠图支持 | 备注 |
|---|---|---|---|
| `2` 爆破战 | `7/9/11/13` + 约战组 `10/14`（新手 `ct=4` 仅 `7`） | `921`(沙漠2025)、`919`(街区2024)、`914`(军工厂2)、`1`(沙漠Ⅱ) | 官服实测 `ch=74` 支持到 **14 回合** |
| `8` 娱乐爆破 | `7/9/11/13`（仅 `ct=999`） | `921/919/914/1` | 普通频道 `ct=1` 拒返 `-4` |
| `23` 鬼魂 / `27` 赏金 / `61` 经典 / `66` 狂欢 | 最高 `13`（`27` 约战组 `14`） | 仅 `1`(沙漠Ⅱ)，不含 `921/919` | 均无 `20` 回合 |

- **联通二区（sid=5）25 个实测频道 `channelType` 分布**：`ct=1`（12 个，含 `74/79/82/107` 等）、`ct=4`（2 个，新手保护）、`ct=2/3/101/106/205/217/220/221/222/223/224`（各 1 个；`ct=3` 跨服约战频道 `83` 当前不可用）；**未下发 `ct=214`（武器自定义）与 `ct=999`（内网测试）**。

---

## 7. 已验证硬约束（结论表）

| 项 | 结论 | 证据 |
|---|---|---|
| 爆破合法回合 | `7/9/11/13` + `10/14`，**无 20** | 线上 CDN GameData 与本地表一致 |
| 爆破合法地图（ct=1） | 20 张，含 921/919/914/40/18/1/70/78/80/680/690/918/54/51/41/14/2/30/13/24 | `channel_map_sort` type=2 |
| 910(玛雅逃亡)/31(死亡沙漠)/42/88 | **不在爆破白名单** | 实测 `-7` |
| `updateRoom` 改图/改模式 | 被拒，roomList 状态不变 | 实测 + roomList 核对 |
| 被拒 updateRoom 是否泄漏到战斗层 | **不泄漏** | 直连官服战斗服读 `RoomData`：与大厅一致 |
| `isGmCreated=true`（客户端） | 被忽略 | 实测仍 `-7/-8`；回包 `gmCreated:false` |
| `gmCreated=true`（服务端字段名） | 同样被忽略 | 实测 |
| 自定义武器房 | 需 `channelType=214` + 房卡 `1087` + `vipLv≥10`；否则 `-14` | `weapon_customize` + 实测 |
| `customizeWeaponRoundNum` | 是「剩余可用局数(10场)」，不是单局回合 | AS3 渲染「剩余可开启局数」 |
| 测试/预发布区服 | 41/38/35 无权限；1 大厅端点超时 | 实测 |
| 多端点（2000/2001/2002/2003/2004/3000） | 频道列表/类型/域名完全一致 | 实测 |
| 跨服 groom / roomProxys(2100) | 本服未开放/拒连 | 实测 |
| 战斗层 RoomData | 由战斗服按房间配置下发，客户端改不了 | 实测 |

---

## 8. 错误码表

| 码 | 文案 | 触发 |
|---|---|---|
| 2001 | 房间名为空 | 空房名 |
| 2002 | 房间名超过12个字 | 房名超长 |
| 2003 | 房间密码超过50个字 | 密码超长 |
| 2004 | 房间最大人数非法 | 人数不在白名单 |
| 2005 | 房间游戏类型与频道类型不符 | 模式不在该频道类型 |
| 2006 | 房间游戏类型非法 | 模式/子模式组合非法 |
| 2007 | 房间游戏地图非法 | 地图不在该模式白名单 |
| 2008 | 房间游戏规则非法 | ruleType 非法 |
| 2009 | 房间游戏规则内容非法 | ruleValue 非法 |
| 2010 | 房间游戏复活时间非法 | reLiveTime 非法 |
| 2011 | 房间不允许开启观察者 | observerFlag 非法 |
| 2012 | 强袭武器配件评分不满足 | bagDataWeaponSlotScore 不足 |
| 2013 | 频道只支持Unity | 频道引擎限制 |
| -14 | （无文案，较新） | 自定义武器房条件不满足 |

`callBackCanNotCreateRoom` 的参数是 `-(code - 2000)`（如 `-7` 表示 `2000 + abs(-7) = 2007`）。

---

## 9. 战斗层协议（实测）

### 9.1 登录类型（`method 2` 的 `#200`）

| loginType | 行为 |
|---|---|
| 0（Flash） | **完整握手**：回 `1000 → 12(RoomData) → 3(OnGameinitData) → 242 → 44 → 127 → 1` |
| 1（Unity） | 正常 Unity 登录 |
| 2（Fake） | 只回 `method 1`，**不下发 RoomData** |

> 想读 RoomData 做对照实验，用 `login_type=0` 直连官服战斗服即可。

### 9.2 LoginData 字段（`method 2`）

```
#1   roomId
#2   userId / charId
#3   timestamp（字符串）
#4   sign（登录服签发）
#100 sceneHost
#101 scenePort
#200 loginType
#201 additionalJson
#202 npGray
```

### 9.3 RoomData（`method 12`）字段表

**源码可证**（`D:\QQData\SkinStudio_Data\Managed\SSJJ.Contract.dll` 的 protobuf-net 类 `NetData.RoomData`，22 字段）：

| # | 字段 | 类型 | 语义 |
|---:|---|---|---|
| 1 | `_raceType` | Int32（非空） | 模式 |
| 2 | `_sceneId` | Int32? | 地图 |
| 3 | `_winCondition` | Int32? | 胜利条件 |
| 4 | `_winScore` | Int32? | 胜利目标分 / 回合数 |
| 5 | `_subRaceType` | Int32? | 子模式 |
| 6 | `_sectionTime` | Int32? | 时间限制 |
| 7 | `_reLiveTime` | Int32? | 复活时间 |
| 8 | `_isPromise` | Boolean? | 约战标记 |
| 9 | `_playerNum` | Int32? | 人数上限 |
| 10 | `_isMatch` | Boolean? | 匹配房 |
| 11 | `_pveLevel` | Int32? | **编号存疑，见下** |
| 12 | `_botLevel` | Int32? | 人机等级 |
| 13 | `_freeType` | **String** | 自由类型（注意是字符串） |
| 14 | `_fairFlag` | Boolean? | 公平竞技 |
| 15 | `_bulletStorm` | Boolean? | 弹幕风暴 |
| 16 | `_channelData` | Int32? | 频道/来源标识（**此前未涉及**） |
| 17 | `_strikeLevel` | Int32? | 强袭等级 |
| 18 | `_roomId` | **String** | 实测为 `"host$port$roomId"` |
| 19 | `_udpOptimize` | Boolean? | UDP 优化 |
| 20 | `_isLoadFreeTypeRes` | Boolean? | 加载 freeType 资源 |
| 21 | `_needAce` | Boolean? | 是否需要 ACE 反作弊 |
| 22 | `_canVote` | Boolean? | 是否允许投票踢人 |

**实测对照**（爆破 × 沙漠2025 × 13回合 × 16人）：
`#1=2`、`#2=921`、`#3=3`、`#4=13`、`#6=120000`、`#9=16`、`#18="host$port$roomId"`。

**编号规则（推断，6 个实测点吻合）**：字段号 = 类中声明顺序（1 起）。
`#6`、`#18` 是强区分点，排除"按字母序隐式编号"的可能。

> 注意：抓包规格书里 `#2` 写作 SubRaceType，但实测 `#2` 是 SceneId（921）。以实测为准。

**异常点（已解决）**：实测 `#11 = 13`（与 `_winScore` 同步）。
2026-12-08 直连战斗服复测（`ruleValue=14` 的房）：`#4 = 14`、**`#11 = 14`** → **`#11` 是 `#4` 的镜像字段，不是独立隐藏杠杆**。
推断：战斗服侧 proto 在 #11 有一个与 winScore 同值的字段（如 `maxRound`），但它跟随 `#4`，**无法单独设为 20**。

**另一处确认**：`#16 _channelData` 实测 = **频道类型**（ch=74 为 ct=1 时 `#16=1`；ch=66 为 ct=220 时应为 220）。
`#6 _sectionTime` 与回合数无关，固定 120000（爆破族）。
`#19 _udpOptimize=1`、`#20 _isLoadFreeTypeRes=1`、`#21 _needAce=0`、`#22 _canVote=0` 均为服务端按房型决定的常量。

### 9.3.1 LoginData（`method 2`）字段类型（源码可证）

| 字段 | 类型 | 字段号（实测） |
|---|---|---|
| `_roomId` | Int64 | #1 |
| `_userId` | Int64 | #2 |
| `_timestamp` | String | #3 |
| `_sign` | String | #4 |
| `_sceneHost` | String | #100 |
| `_scenePort` | Int32? | #101 |
| `_loginType` | `LoginDataType?`（Flash=0 / Unity=1 / Fake=2） | #200 |
| `_additionalJson` | String | #201 |
| `_npGray` | Boolean? | #202 |

> 注意：`LoginData` 用的是**显式**字段号（有 100/200 段跳号），而 `RoomData` 是**隐式声明顺序**——两者规则不同，不要混用。

### 9.4 结论

**战斗服下发什么，客户端就打什么**；大厅房配置 → 战斗服 RoomData 是同步的，普通客户端无法反向指定。

---

## 10. 实测脚本与用法

```powershell
# 1) 建房（观察错误码，仓库根目录运行）
python ssjj-tool\scripts\create_custom_room.py --sid 5 --user 29917423 --pass $env:SSJJ_PASS `
  --race-type 2 --rule-type 3 --rule-value 14 --scene-id 921 --limit 16 --channel 74 --hold 0

# 2) 挂房（让别人进）
python _goal_lobbytest\hold_normal_room.py 29917423 $env:SSJJ_PASS 74 1800

# 3) 大厅↔战斗层对照（读 RoomData）
python _goal_lobbytest\discrepancy_test.py 29917423 $env:SSJJ_PASS          # 基线
python _goal_lobbytest\discrepancy_test.py 29917423 $env:SSJJ_PASS upd      # 先改房再开局

# 4) 多端点探测
python _goal_lobbytest\multi_endpoint.py 29917423 $env:SSJJ_PASS

# 5) 只读扫描房间（按权威 channel_map_sort 审计异常房）
python _goal_lobbytest\scan_cross_rooms.py 29917423 $env:SSJJ_PASS

# 6) 本地协议对齐与 5 维度边界回归测试（47 passed, 51 subtests）
Push-Location ssjj-tool; python -m pytest tests/test_room_alignment.py tests/test_protocol_client.py -v; Pop-Location
```

Python 依赖：`C:\Users\Administrator\AppData\Local\Programs\Python\Python312\python.exe`（带 tkinter 的那个）。

---

## 11. 已排除路径清单（别重复）

1. `createRoom` 任意地图/规则/人数 → `2007/2008/2009/2004`
2. `updateRoom` 改图/改模式/省 `sceneId`/置 0/最小字段 → 被拒或静默忽略
3. 无子模式（如 `raceType=2` 爆破）传 `subRaceType≠0` → `2006`（注：带子模式的特殊战 `raceType=4` 必须传合法 `subRaceType=41..46`，实测 `4/44×921` 建房成功，直传 `44/0` 反而返 `2006`）
4. `raceType=999` → `2004`（无配置；客户端仅作前端测试输入框占位）
5. AMF 类型混淆（字符串/浮点/布尔/超大整数）→ 仍按严格校验拒绝
6. `bean.RoomInfoEx` / `bean.RoomInfo2` / `groom_contract.v1.bean.GlobalRoomInfo` / `bean.GlobalRoomInfoEx` → 无建房回包
7. `isGmCreated` / `gmCreated` / `createCharVipLv` → 被忽略
8. `quickStartFlag=true` → 走同一校验
9. 游戏中（`status=2`）`updateRoom` → 仍被拒
10. 先建原生房（132×910）→ `startGame` → 再建 2×910 → 仍 `-7`
11. 自定义武器房 → `-14`（缺房卡 1087/频道 214/vip）
12. `createRaceRoom` → 只建排位容器，不进大厅列表
13. `fastJoinRoom` 无匹配 → 不代建
14. 测试服/预发布服/跨服 groom/roomProxys → 不可达
15. 多端点 → 全同
16. 大厅→战斗层不一致 → 无（实测同步）

---

## 12. 未解问题与假设

**问题**：官服存在「20 回合 / 2 小时 / 跨模式图」的房（用户实测打满 20 回合、战绩 20:10），普通玩家如何创建？

**已知边界**：普通客户端在大厅层的所有路径都被校验；战斗层 RoomData 与大厅同步。

**剩余假设（按可能性）**：

| 排序 | 假设 | 说明 |
|---|---|---|
| 1 | 房对象本身由**服务端特权（GM/运营模板）**写入 20 | 普通账号建不出；可能是别人建的房，用户“进了”而非“建了” |
| 2 | **另一个平台/渠道版本**（腾讯等）原生支持 20 回合/120 分钟 | 4399 账号进不去那套服 |
| 3 | **战斗服被整体重定向**到私服 | 需所有参与者装同一启动器/改 hosts，用户“正常进房”不太像 |
| 4 | 服务端存在**未发现的校验缺陷**（特定请求组合） | 已测类型/重复/缺省/竞态/别名/端点，均无缺口 |

**下一步建议**：拿到那间房的**房间信息面板截图**（模式/地图/**创建者名字**），即可判定 1/2/3；或拿到该房的 `roomId` 做只读字段读取。

### 12.1 新增未验证路径（2026-12-08 补充，尚未实测）

| 编号 | 路径 | 依据 | 预期 |
|---|---|---|---|
| N1 | `createRoom` 指定 `roomDisplayId`（非 0） | `bean.RoomInfo` 31 字段里 `roomId` 与 `roomDisplayId` 分离，现有脚本恒传 0 | 若服务端用它查运营模板房，可能命中特权配置 |
| N2 | `createRoom` 传 `gameLimitNumber`（非 0） | 该字段在 RoomInfo 里存在，现有脚本恒传 0；注释称"服务端填充" | 若服务端取客户端的值，可绕过 `ruleValue` 白名单 |
| N3 | `isUnlimitedSpeed=true` | 31 字段里的布尔项，从未测过 | 未知，可能影响时间/回合上限 |
| N4 | 战斗层 `RoomData #11` 隐藏字段 | §9.3 异常点 | **已证伪（§12.4 B）**：`#11` 是 `#4` 的镜像，随 winScore 变化，无独立杠杆 |
| N5 | 战斗层 `RoomData #16 _channelData` | 客户端类有此字段，从未读取 | 可反推特权房的创建渠道/模板 |
| N6 | `_canVote=false` 的特权房 | §9.3 字段 22 | 说明该类房天然不能投票踢人 |

### 12.2 读房探针（验证上述假设的唯一手段）

战斗层 `method 12` 的 `RoomData` 是服务端下发、客户端无上行通道，**只能读不能写**。
因此验证 N4/N5/N6 的方法只有：进入目标房后抓 `method 12` 的完整 22 字段。

- 战斗服登录用 `LoginData`（§9.3.1），`loginType=0`（Flash）会触发完整握手并下发 `RoomData`（§9.1）。
- 本机可用工具：`ssjj-tool/protocol_client/battle_bridge.py`（BootConfig + Stage-1 预登录）、`_goal_lobbytest/discrepancy_test.py`（大厅↔战斗层对照）。
- 反编译参考：`re/阴翳1.1-逆向报告.md` §9（战斗层 `DispatchUdpPacket`/`BuildCommandPacket` 可被整体接管，证明接收路径可 hook）。

### 12.3 2026-12-08 实测：N1/N2/N3 全部证伪，20 回合在配置层就不存在

**实测环境**：联通二区（sid=5）、账号 29917423、ch=74（ct=1）、地图 921、人数 16。
脚本：`_goal_lobbytest/probe20.py`、`probe20b.py`、`probe20c.py`。

| 用例 | 请求 | 结果 |
|---|---|---|
| 基线 | raceType=2 / 921 / ruleType=3 / ruleValue=13 | **建房成功** |
| ruleValue=20 | 同上，ruleValue=20 | `-8` → **2008 规则非法** |
| **N2** gameLimitNumber=20 | ruleValue=13 + `gameLimitNumber=20` | 建房成功，但回包 `gameLimitNumber=16` → **被服务端用 limitNumber 覆盖，无效** |
| **N1** roomDisplayId=1 / 74 | `roomDisplayId=1`、`=74` | 建房成功，回包 `roomDisplayId=10` → **服务端自增分配，不是模板 id，无效** |
| **N3** isUnlimitedSpeed=true | `isUnlimitedSpeed=true` | 建房成功，回包 `false` → **无效** |
| 跨模式地图 | scene=910 / 88 | `-7` → **2007 地图非法** |
| ruleType 扫描 | ruleType=0/1/2/4 + raceType=2 | 0 部分合法（3/5/10），**1/2/4 全部 2008** |

**ruleType=3 的真实上界（ch=74 实测）**：`7/9/11/13/14` 合法；`15/16/18/20` 全部 2008 → **上界 14**。

**全频道扫描（25 个频道）**：`ruleValue=20` 全部 2008；`scene=910` 全部 2007。
（ch=491/494/1060/1080/1110 返回 2005/2004，说明这些频道的模式/人数白名单不同，但同样不接受 20/910。）

**权威表交叉验证（源码可证，`channel_roomRule.json` 全表）**：

| ruleType | 全局允许值并集 | 说明 |
|---|---|---|
| 0 | 1/2/3/4/5/8/10/15 | 复活秒数/难度 |
| 1 | 10/20/30/40/50/60/80/100/150/200 | 杀敌数/人数——**20 只存在于这里** |
| 2 | 5/8/10/12 | 时间（分钟）——**最大 12，不存在 120** |
| 3 | 1/3/5/7/9/10/11/13/14/15 | 回合数——**最大 15，不存在 20** |
| 4 | 1/2/3 | PVE 难度 |

**模式 2（爆破）的 ruleType=3 允许值**：所有频道类型均为 `7/9/10/11/13/14`（ct=4 新手仅 `7`，ct=209/214/20001 无 10/14）。
**模式 2 的地图白名单**：所有频道类型都是同一批 20 张，**不含 910/88/31/42**。
**排位默认（`race_map.json`）**：爆破 `ruleValue=8`、`sectionTime=105000`。

#### 结论（已证伪 → 结论升级）

**「20 回合 / 2 小时 / 跨模式地图」的爆破房，在 4399 联通二区当前版本不可能通过大厅协议产生。**
不是"服务端校验严格"，而是**配置表里根本不存在这些值**：
- `ruleType=3` 全服上限 15（爆破 14），无 20；
- `ruleType=2` 全服上限 12 分钟，无 120；
- 模式 2 的地图白名单跨所有频道类型固定，无跨模式图。

因此 §12 的四个假设需要修正为：

| 排序 | 修正后的假设 | 说明 |
|---|---|---|
| 1 | **服务端运行时直接写入**（DB/内存改 `winScore`，非配置表） | 常规 GM 工具也建不出，因为白名单里没有 20 |
| 2 | **另一套服务端配置/版本**（不同渠道或历史版本 GameData 含 20） | 4399 现网 GameData 与本地表 100% 一致（§6.2） |
| 3 | **用户记错模式**：那间房可能是 `ruleType=1` 的 20（变异/团队 20 杀敌），而非爆破 20 回合 | 20 只存在于 ruleType=1 |
| 4 | 客户端漏洞 | 已由本次全频道 × 全 ruleType 实测排除 |

**下一步**：拿到那间房的**模式名 + 计分板截图**。若计分板是「20:10 回合」，则只能是假设 1/2；若其实是杀敌数 20，则是假设 3，问题自动消失。

### 12.7 「18 人房」真相：观战位，不是特权通道（2026-12-09，已更正）

**先更正**：§12.7 初版把这间房判为"服务端特权通道的首个实证"，**这个判断是错的**。
实测证明它只是 **`observerFlag=True` 带来的 +2 观战位**，任何玩家都能建。

**观测对象**：ch=82 的 displayId=6「终极变异，活到世界尽头！」

| 字段 | 值 |
|---|---|
| raceType / sceneId | 14（终极变异）/ 31（死亡沙漠） |
| ruleType / ruleValue | 3 / 13（13 回合） |
| gameLimitNumber | **16** |
| limitNumber | **18** |
| observerFlag | **True** |
| accessNumber | 16 → 我进去变 17（占观战位） |
| isEncrypt | False（无密码） |
| 房主 | 水晶梨（vipLv 9） |

**A/B 实测（`probe_observer_slots.py` + `_sweep_slots.py`，ch=82，模式 14）**：

| 请求 limit | observerFlag | 回包 limitNumber | 回包 gameLimitNumber |
|---|---|---|---|
| 2 / 4 / 8 / 10 / 12 | **True** | **16** | 2 / 4 / 8 / 10 / 12 |
| 16 | **True** | **18** | 16 |
| 2 / 4 / 8 / 10 / 12 | False | 2 / 4 / 8 / 10 / 12 | 同左 |
| 16 | False | 16 | 16 |

**规则（实测归纳）**：

```
observerFlag = False → limitNumber = gameLimitNumber = 请求人数
observerFlag = True  → limitNumber = max(16, 请求人数 + 2)
                        gameLimitNumber = 请求人数（真正的战斗位）
```

即：**开观战会额外加 2 个观战位**，且 `limitNumber` 有个 16 的下限。
所谓「无人数上限的变异房」= **16 个战斗位 + 2 个观战位**，不是 GM 特权。

**结论修正**：
1. `createRoom` 的人数白名单 `{2,4,8,10,12,16}` 仍然成立（18 是引擎算出来的派生值，不是可提交值）。
2. 客户端**可以直接做出这种房**：`game_limit=16` + `observer_flag=True`。
3. §12 的假设 1（服务端特权）**本案例不成立**，之前"首个实证"的表述已在本文更正。
4. `updateRoom` 在本实现下**不返回任何回调**（4 种改法全部超时且服务端状态不变），
   说明该 RPC 可能已被服务端忽略或需要不同参数形态，不能作为提权手段。

### 12.8 人数上限超发：已排除项与待验证假设（2026-12-09）

**现场信息**（用户实测，非本机抓包）：跨高 6 房（变异）游戏内 TAB 显示上限 **16**，
实际涌入 **50+ 人**；用户强调**不是 GM 创建，是协议手段**。

**本机复测时该房已散场**：`access=4 / gameLimit=16 / limitNumber=18 / status=0`，无法复现。

**已逐项排除（均为本机实测）**：

| 假设 | 做法 | 结果 |
|---|---|---|
| 提交超大 `limitNumber` | 18/20/24/32/255/65535/2147483647/4294967295 | 全部 `2004` |
| 提交负数/0/小值 | -1/-2/0/1/3/5/7/9/15/17 | 全部 `2004` |
| 类型混淆 | `limitNumber="16"` / `"999"` / `16.0` / `16.5` | `"16"` 与浮点被**截断成 16** 后通过；`"999"` 仍 2004 |
| 用 `gameLimitNumber` 塞大值 | `gameLimitNumber=50/100/999/65535` | 服务端**一律覆盖**为 `gameLimitNumber = limitNumber` |
| 观战位推导 | `observerFlag=True` 时 `limitNumber = max(16, gameLimit+2)` | 只能到 18，无法放大 |
| `updateRoom` 改人数/回合 | 4 种组合 | 无任何回调，服务端状态不变 |
| `joinRoom` 额外参数（观战身份） | `[rid,'',True]` / `[rid,'',1]` / `[rid,1]` / `[rid,'','observer']` | 服务端完全不回包（参数形态不被接受） |

**尚存的两个假设（需现场配合验证）**：

1. **已开局房（`status=2`）不校验人数** ← 最可能。
   依据：本机首次加入 6 房时它正是 `16 人 / gameLimit=16 / status=2`，**已满员却仍被接纳**（变 17 人）。
   若成立，则"50 人"= 匹配开始后所有人用普通 `joinRoom` 硬塞，**不需要任何特殊参数**。
2. **变异模式的感染者/观战不计入人数**：变异玩法下被感染玩家转为僵尸，可能不占 `accessNumber`。

**验证方案（下次该房有人时执行）**：

```
每 5 秒采样一次 roomList 的 accessNumber / gameLimitNumber / status
当 status=2 且 accessNumber 持续 > gameLimitNumber 时，用另一账号普通 joinRoom
  → 成功 = 假设 1 成立（容量只在 status=0 时生效）
  → 失败 = 另有机制，需追问现场玩家的进入方式
```

**关键待确认信息**：那 50 多人是**点房间列表"加入"进来的**，还是用了某个工具/特殊操作？
这个答案直接区分"服务端容量只在开局前校验"与"存在协议后门"。

### 12.9 后门调查：房 6 指纹已可完全复现（2026-12-09）

**结论先行**：房 6 的"特殊"全部由**客户端 `bean.RoomInfo` 字段**决定，服务端原样保留。
不需要 GM，任何人用协议都能造出同指纹的房。

**复现实验（`_goal_lobbytest/probe_create_flags.py`，ch=82，模式 14/场景 31/3-13）**：

| 提交字段 | 回包 limitNumber | gameLimitNumber | quickStartFlag | mateBoomHurtInvalid |
|---|---|---|---|---|
| 不传（基线） | 16 | 16 | False | False |
| `quickStartFlag=True` | 16 | 16 | **True** | False |
| `mateBoomHurtInvalid=True` | 16 | 16 | False | **True** |
| 两者都 True | 16 | 16 | **True** | **True** |
| 两者 True + `isJoin=False` | 16 | 16 | True | True |
| 两者 True + `observerFlag=True` | **18** | 16 | True | True |

最后一行 **与房 6 完全一致**（`limit=18 / game=16 / qsf=True / mbhi=True / obs=True`）。

**由此确定的结论**：

1. `quickStartFlag`、`mateBoomHurtInvalid`、`observerFlag` 都是**客户端可写且服务端不回写**的字段 —— 这就是"协议手段"的全部来源，与 GM 无关。
2. `limitNumber` 仍受人数白名单约束（只能 2/4/8/10/12/16），18 是 `observer` 派生值。
3. **待验证的核心假设**：`quickStartFlag=True` 的房（快速开始房）可能**跳过人数校验**。
   这一条无法用单账号证明，需要第二个账号在 `qsf=True` 的房里反复 `joinRoom` 看是否被 `callBackRoomFull` 拦住。

**复现配方（可直接用）**：

```python
lobby.create_room(
    room_name=..., race_type=14, sub_race_type=0, scene_id=31,
    game_limit=16, observer_flag=True, rule_type=3, rule_value=13,
    channel_id=82,
    extra_fields={"quickStartFlag": True, "mateBoomHurtInvalid": True},
)
# → limitNumber=18, gameLimitNumber=16, quickStartFlag=True, mateBoomHurtInvalid=True
```

### 12.9.1 本轮扫过的其他后门方向（全部为负结果）

从 Lobby SWF 常量池提取到 `LobbyLogic` 的完整成员表，发现以下**此前从未记录**的 RPC：

```
changeGameToObserver   changTeam   isReStartGame   reStartGame
inviteJoinRoom         batchInviteJoinRoom        testCrystalNum
```

逐个实测（`probe_new_rpcs.py`，多参数形态）：

| RPC | 结果 |
|---|---|
| `changeGameToObserver` | 各种参数形态均**无回包**（仅收到无关推送） |
| `changTeam` | 无回包 |
| `inviteJoinRoom` / `batchInviteJoinRoom` | 无回包 |
| `isReStartGame` / `reStartGame` | 无回包 |

另外两条路也已排除：

| 方向 | 做法 | 结果 |
|---|---|---|
| `createRoom` 用 Flash 的 **Params 精简形态**（`{ruleType,ruleValue,limitNumber,sceneId,roomid,subModeId}`） | 6 种组合 | **服务端完全不回包**（只接受带 `$class` 的 `bean.RoomInfo`） |
| `quickStartGame` / `fastStartGame` / `quickStart` RPC | 6 种参数形态 | 无回包（这些是客户端命令名，不是网络接口） |

**剩余唯一有价值的方向**：`qsf=True` 房的人数校验行为（需双账号），以及
`changeGameToObserver` 在"已进房 + 已开局"状态下的真实调用形态（可能需要先处于战斗中）。

### 12.10 「幽灵房主」防踢模型（2026-12-09 现场线索 + 本机排除实验）

**现场描述**（用户实测，非本机）：

1. 房间 16 人上限 + 2 观战席；
2. **外侧房间列表显示 0/16**；
3. 进房后**看不到房主**；
4. 房间列表里**找不到房主**；
5. 能打出 **9v8（17 人）** ——"房主压根不在房间里，却直接进了战斗"。

**本机已排除的实现路径**：

| 尝试 | 结果 |
|---|---|
| 建房 → `startGame` 拿票 → `leaveRoom`（普通房 / `qsf=True` 房） | 房间**立即消失**（0s 起列表就查不到） |
| 提交 `keepOn=True`（"保持房间"字段） | 服务端**强制回写 False**，不可控 |
| 提交 `quickStartFlag=True` + `mateBoomHurtInvalid=True` | 保留，但**不影响**房间存活 |

→ 说明"房主退房后房间仍存在"**不能靠单成员房间实现**，必须有**其他成员留着**。

**因此最自洽的模型（推断，待双账号验证）**：

```
1. 房主建房（16 战斗位 + 2 观战位，observerFlag=True → limitNumber=18）
2. 拉满/部分玩家进房（>=1 人）
3. startGame → 房主拿到战斗票据（sign 与 roomId 绑定，§9.2）
4. 房主 leaveRoom → 房间因仍有其他成员 + 对局进行中而存活
   房主从此不在房间成员列表里（accessNumber 归零/不同步）
5. 房主用票据直连战斗服 → 成为"第 17 人"（9v8）
```

**这套模型精确解释了全部四个现象**：

| 现象 | 解释 |
|---|---|
| 外侧显示 0/16 | 房主已离开，成员计数归零/未同步；房间因对局存活 |
| 看不到房主 | 房主不是房间成员，成员列表里自然没有 |
| 列表里找不到他 | 同上；他只是"战斗服上的一个会话" |
| 9v8（17 人） | 16 名在房玩家 + 1 名仅持票据的房主 |
| **这就是"防踢"** | **无法踢一个不在房间成员列表里的人**；投票踢/房主踢都作用于成员列表 |

**与本项目的对应能力**：

- 「拿票 → 退房 → 持票据连战斗服」这一半**我们已经完全打通**（§17：协议侧成功拿到 `callBackStartGame` 票据并完成 UDP/TCP 建链）。
- 缺的只有最后一步：**官服战斗服要求 nProtect 会话**（§17.10），所以持有票据的自建客户端会被 `ReciveLen = 0` 拒绝。
- 反过来，**官方客户端 + 该票据**就能进——因为 NP 由官方客户端自己完成。

**结论**：所谓"防踢挂"的机制大概率不是"拦截踢人包"（§15 已证明黑名单在服务端），
而是 **"先拿票、再退房"——把自己从房间成员列表里摘出去**，从而让踢人操作无对象。

**验证所需**：两个账号（一个当房主、一个留在房里保持房间存活）。
本机可用 `probe_ghost_host.py` + `launch_battle_by_ticket.py` 组合复现。

### 12.11 35 房 vs 56 房实测：人数上限的真实边界找到了（2026-12-09）

**56 房是决定性样本**：`gameLimitNumber=2`（2 人玩法）却装了 3 人，我进去变 4 人。

| 字段 | 35 房 | 56 房 |
|---|---|---|
| roomName | 大头英雄，暑期狂欢！ | 冷兵器的原始碰撞！ |
| raceType / subRaceType | 19 / 0 | **4 / 41** |
| sceneId | 50 | 9 |
| ruleType / ruleValue | 3 / 7 | **1 / 40** |
| **limitNumber** | 12 | **16** |
| **gameLimitNumber** | 12 | **2** |
| **accessNumber** | 12 | **3 → 我进去 4** |
| observerFlag | False | **True** |
| status | 2（对局中） | 2（对局中） |
| 我尝试进房 | **`callBackRoomFull`（被拦）** | **`callBackJoinRoom`（进去了）** |
| 房主在玩家列表 | — | 是（秧词，team=2） |

**结论（两条，均可复现）**：

1. **容量校验只看 `limitNumber`，不看 `gameLimitNumber`。**
   56 房 `gameLimitNumber=2` 却容纳 3 人（我进去 4 人）→ 玩法人数与房间容量是**两个独立字段**。
2. **`observerFlag=True` 会把容量抬到 `max(16, gameLimitNumber+2)`。**
   于是「2 人模式」的房间容量直接变成 **16**：
   玩家可以**占用观战席**当战斗位（`joinRoom` 不区分观战/参战），
   这就是「小人数模式被塞满 16 人」以及 **9v8（16+1）** 的来源。

**35 房则是对照组**：`observerFlag=False`，`limitNumber == gameLimitNumber == 12`，
满员后普通 `joinRoom` 立即被 `callBackRoomFull` 挡住 —— 证明校验本身是有效的，只是**被观战位放大了**。

**复现配方（客户端可直接建，不需要特权）**：

```python
lobby.create_room(
    room_name="2人模式但16容量",
    race_type=4, sub_race_type=41, scene_id=9,
    game_limit=2,            # 真实玩法人数 = 2
    observer_flag=True,      # → limitNumber 被抬到 16
    rule_type=1, rule_value=40,
    channel_id=82,
)
# 回包: limitNumber=16, gameLimitNumber=2  ← 16 个位置，玩法仍是 2 人
```

**与「幽灵房主 / 0-16」的关系**：
56 房房主仍在成员列表里，所以它只解释"容量放大"，不解释"看不到房主"。
后者仍需 §12.10 的双账号验证（拿票后离房）。两者可以叠加：
**用观战位把小房放大到 16 容量 + 房主拿票后离房 = 16 人在房 + 房主以第 17 人身份在战斗里（9v8）且无法被踢。**

### 12.12 跨高 79 房复盘：40-50 人在战斗、房间只显示 8-12 人（2026-12-09）

**两次快照（同一 displayId=79，房间号已换过一次，说明 displayId 会复用）**：

| 字段 | 第 1 次 | 第 2 次 |
|---|---|---|
| roomId | 22654851529821 | 22654851529841 |
| raceType | 3（团队） | 3（团队） |
| sceneId | 83 | **3000（角斗场）** |
| ruleType / ruleValue | 2 / **200** | 2 / **200** |
| limitNumber / gameLimitNumber | 12 / 12 | 12 / 12 |
| accessNumber | 11 → 我进 12 | 8 → 我进 9 |
| observerFlag | False | False |
| 我读到的成员列表 | 12 人（6v6） | 9 人（3v6） |
| 用户现场 | — | **战斗中 40-50 人** |

**两个独立异常**：

1. **规则值越界**：`ruleType=2`（时间制）全表白名单是 `5/8/10/12`，**不存在 200**。
   本机正向复现（`probe_rule_loose.py`，ch=82，模式 3，scene 3000）：

   ```
   rt=2 rv=200  → 2008 房间游戏规则非法
   rt=2 rv=500  → 2008
   rt=2 rv=60   → 2008
   rt=2 rv=12   → OK（对照，同场景同模式可建）
   ```
   → **该房不是用我们这套 `createRoom` 建出来的**，创建方的规则校验比我们松（或走了另一条 RPC）。

2. **战斗人数 ≫ 房间人数**：房间列表/成员列表只有 8-12 人，战斗里 40-50 人。
   → 那些玩家**不是房间成员**，只持有该 roomId 的战斗票据（§12.10 的"拿票后退房"机制）。

**综合模型（与 §12.10 一致，只是规模更大）**：

```
每个玩家：
  joinRoom(roomId)      → 占一个房间位
  startGame             → 拿到与该 roomId 绑定的战斗票
  leaveRoom             → 释放房间位（房间靠其他人/对局继续存活）
  用票直连战斗服         → 进入对局，但不是房间成员
结果：房间列表 8-12 人，战斗内 40-50 人；且这些人无法被房主踢/投票踢（不在成员列表）
```

**对我们的可行性**：
- 「拿票 → 退房 → 持票」这条链路我们**协议侧全通**（§17），只差官服战斗服的 nProtect（§17.10）。
- 「200 分钟」这条规则值**我们建不出来**，说明创建方还有一条我们没找到的入口（值得继续挖：
  `updateRoom` 的正确参数形态、`subModeId` 字段、或非 ct=1 频道）。

**结论**：这间房的"牛逼"来自**两件事叠加** —— 超长局（200 分钟）+ 海量幽灵玩家。
其中幽灵玩家部分机制已明确；200 分钟的创建入口仍未拿到。

### 12.13 改造点在战斗端：UnityProxyData 通道（2026-12-09 定位）

**现场结论**（用户实测）：大厅侧一切正常，**只有进战斗端才能看到被改的数据**（时间 200 分钟、人数 50）。
→ 改造发生在**战斗端与大厅之间的代理通道**，不是 lobby RPC。

**代码证据**（本项目 `protocol_client/battle_bridge.py` 已实现该通道）：

| 项 | 内容 |
|---|---|
| 报文方法号 | **199**（`UnityProxyData`） |
| 结构 | `NetData.UnityProxyData{ Type=1(CALLMSG), Key, Func, repeated Params }` |
| 已知 Func | `getRoomInfo` / `getConfig` / `setBattleRaceType` / `LoginSucc` / `getFriendlyFlag` |
| 应答函数 | `onGetRoomInfo` / `onGetFriendlyFlag` |
| 应答载荷 | **UTF-8 JSON 字符串**（放在 Param[0]） |

**房配置 JSON 的实际字段（源码里的构造，offline 路径）**：

```json
{
  "channelName": "...",
  "channelId":   82,
  "roomId":      70,
  "roomName":    "...",
  "limitNumber": 16,      ← 房间人数上限，由「大厅」回答给战斗端
  "battleType":  0
}
```

**关键点**：

1. `limitNumber` 是**大厅回答给战斗端的值**，走的是这条代理通道，不是战斗服的 RoomData。
   只要改写这个 JSON 里的 `limitNumber`，战斗端看到的上限就变了。
2. `setBattleRaceType` 是客户端上报的战斗类型，同样在这条通道上 —— 模式/规则可能由此影响。
3. 本项目自己的 `risk/proxy`（`hid.dll`）**已经在实现 `onGetRoomInfo` 应答**（
   `handle_battle_proxy_frame`），也就是说改造成"改写数值"只是改一行 payload 的事。
4. 战斗服**不校验 `playerNum`**：§12.11 实测过 room 56（`gameLimitNumber=2`）里塞了 3 人还能继续进。
   所以只要客户端侧的上限被放大，人数就能真的超员。

**由此得到的机制模型**：

```
战斗端启动 → 通过 method 199 向「大厅/代理」要房配置
           → 应答 JSON 里的 limitNumber（以及 getConfig / setBattleRaceType）
           → 战斗端以此决定人数上限与显示的规则
战斗服      → 不校验 playerNum / sectionTime，照单全收
⇒ 改写这条 JSON = 50 人房 + 超长局；大厅房间列表完全不受影响（所以外面看正常）
```

**仍未确证的一点**：`sectionTime=200 分钟`（`RoomData #6`）究竟是被 `getConfig` 覆盖，
还是由 battle 端本地按 JSON/客户端配置显示。验证方法：
在战斗端运行期间抓 **method 199 报文的完整收发**（这条通道是明文的 protobuf，无需解密），
对比官方正常房与"大佬房"的 JSON 差异。

**获取该通道报文的两条路**：
1. 官方启动器启动战斗端时，代理 DLL（本项目的 `hid.dll` / 或大佬自己的 DLL）天然在中间，直接记录；
2. 自己实现一个本地代理，让战斗端连过来（本项目 `run_battle_proxy_relay` 已是雏形）。

> 注意：这条通道的最大障碍仍是启动战斗端要过 **nProtect**（§17.10）。
> 但"大佬"显然绕过了 —— 说明他的 DLL 是**注入到官方战斗端进程内**（DLL 劫持/注入），
> 而不是自建客户端。这也解释了为什么大厅侧完全无痕。

### 12.14 抓包实测：试图在中继上改写 method 199（2026-12-09，负结果）

**目标**：用本地 TCP 中继夹在官方战斗端与战斗服之间，抓 `method 199` 并改写 `limitNumber`。

**已实现**：

| 工具 | 作用 |
|---|---|
| `_goal_lobbytest/relay_battle.py` | TCP MITM 中继：双向转发、解析帧、遇 199 的 `getRoomInfo/onGetRoomInfo` 时改写 JSON 里的 `limitNumber`，并落盘全部帧 |
| `launch_battle_by_ticket.py --proxy=host:port --direct-proxy` | 取票后把 `scene_tcp_proxy`（BootConfig Tag 20）与 `is_direct_proxy` 写进 BootConfig，再启动官方战斗端 |
| `relay_target.json` | 启动器把票据里的真实战斗服地址写给中继，中继据此回连 |

**实测过程与结果**：

```
取票成功: gd197.ssjj.abd007.com:1811  roomId 22654851529904  sign 9d66…
已写入 relay_target.json
launch result: ok  pid=22728  (含 scene_tcp_proxy=127.0.0.1:27999, is_direct_proxy=True)

中继侧: 127.0.0.1:27999 始终只有 LISTENING，没有任何 ESTABLISHED
战斗端侧: 出网直接连 CDN(HTTP) 与真实战斗服，未经过中继
```

→ **`scene_tcp_proxy` / `is_direct_proxy` 这两个 BootConfig 字段并没有让战斗端把 TCP 改道到本地中继**
（至少在我们当前的编码方式下不生效）。

**结论**：网络层 MITM 这条路走不通，**必须在进程内截获**：
把改写逻辑放进注入战斗端的 DLL（本项目的 `hid.dll` / `version.dll` 劫持位），
在 Socket 收发的内存里改 method 199 的 payload ——这正是"大佬"的做法，也解释了大厅侧完全无痕。

**下一步（未做）**：
1. 在 `risk/proxy` 的 DLL 里加一个「method 199 改写」钩子（读取环境变量控制的 `limitNumber`）；
2. 或先做**只读抓包**：让 DLL 把 199 报文原样落盘，先确认官方正常房里 199 的实际内容与字段；
3. `sectionTime`（200 分钟）是否也走这条通道，需同一份抓包确认。

**运维备注**：`ch=82 跨服高手频道` 在本次实测期间**反复上下线**（`LobbyError: 当前不可用`），
取票需要重试，建议脚本内置 3~4 次重试（已在 `launch_battle_by_ticket.py` 实现）。

### 12.4 2026-12-08 追加证据：只读全服扫描 + 战斗层 RoomData 实测

**A. 只读扫描全服 284 个房间（`_goal_lobbytest/scan_rooms_full.py`，只发 getRoomChannel/roomList）**

| 检查项 | 结果 |
|---|---|
| 模式 2 房中 `ruleType=3` 的值分布 | **只有 7(×6) / 9(×1) / 11(×1) / 13(×19)** —— 无 14、无 20 |
| 模式 2 房中地图超出白名单 | **0 间** |
| 全服 `ruleValue=20` 的房间 | **3 间，全部是 `raceType=5` + `ruleType=1`**（20 杀敌/20人），无一是爆破 |

即：**现网活跃房间里，不存在任何「>13 回合」或「跨模式地图」的爆破房**。

**B. 直连战斗服读 RoomData（`_goal_lobbytest/read_roomdata.py`，建 14 回合房 → startGame → loginType=0）**

```
#1  _raceType   = 2      #2  _sceneId    = 921    #3  _winCondition = 3
#4  _winScore   = 14  ← 与 ruleValue 一致
#6  _sectionTime= 120000 #9  _playerNum  = 16
#11 ???         = 14  ← 镜像 #4，非独立字段
#16 _channelData= 1    ← = 频道类型(ct)
#18 _roomId     = "xm032.ssjj.abd007.com$7357$20455828208078"
#19 _udpOptimize= 1      #20 _isLoadFreeTypeRes = 1
#21 _needAce    = 0      #22 _canVote = 0
```

**结论（三条独立证据链闭合）**：

1. 配置层：`ruleType=3` 全服上限 15，爆破 14，**无 20**；`ruleType=2` 上限 12 分钟，**无 120**。
2. 客户端层：25 频道 × 全 ruleType 实测，20 回合与跨模式图**全部被拒**（2008 / 2007）。
3. 现网层：284 个活跃房间中**没有一间**异常爆破房，唯一的「20」是 `raceType=5 + ruleType=1`。
4. 战斗层：`#11` 只是 `#4` 的镜像，**不存在"隐藏 20 回合"字段**。

→ **「20 回合 / 2 小时 / 跨模式地图」的爆破房，客户端侧无任何可行路径。**
唯一剩下的解释是：服务端运行时直接改数据（非配置表），或那间房根本不是爆破 20 回合（而是 ruleType=1 的 20）。
**建议优先验证假设 3**：要一张那间房的计分板截图即可一锤定音。

### 12.5 2026-12-08 实测：可达上限找到了 —— 变异系 15 回合 + 跨模式地图

既然爆破锁死 14 回合、地图固定 20 张，那就换问法：**全服最大回合数与最大地图自由度在哪。**

**A. 权威表给出的候选（ct=1 可用）**

| 模式 | 名称 | ruleType=3 合法值 | 地图数 | 含热门图 |
|---|---|---|---|---|
| 2 | 爆破战 | 7/9/10/11/13/**14** | 20 | 921 |
| 119 | 变异进化 | 13/**15** | 12 | 31、42、921、919、920、913 |
| 170 | 变异乱斗 | 9/11/13/**15** | 13 | 31、921 |
| 134 | 次元异变 | 9/11/13/**15** | 13 | 31、921 |
| 15 | 刀锋战士 | 7/9/13 | **38** | 921 |
| 19 | 大头英雄 | 5/7/9/11/13 | **35** | 921 |
| 132 | 变异追逐 | 3/5/7 | 1 | **910 玛雅逃亡**（但 ct=1 不允许该模式） |

**B. 实测（ch=74，账号 29917423，脚本 `_goal_lobbytest/probe_modes.py`）**

| 用例 | 结果 |
|---|---|
| 爆破 × 921 × **15** 回合（对照） | `-8` → 2008，确认爆破锁死 |
| 变异进化(119) × 921 × **15** | **建房成功** |
| 变异进化(119) × **31 死亡沙漠** × **15** | **建房成功** |
| 变异进化(119) × 919 街区 × 13 | 建房成功 |
| 变异乱斗(170) × 921 / 31 × **15** | **均建房成功** |
| 次元异变(134) × 921 / 31 × **15** | **均建房成功** |

**C. 结论：可达上限对照表**

| 需求 | 最优解 | 说明 |
|---|---|---|
| 回合数最多 | **变异系（119/170/134）15 回合** | 全服上限 15，只有变异系在 ct=1 放开 |
| 地图自由度最高 | **刀锋战士(15) 38 张 / 大头英雄(19) 35 张** | 含 921，回合 13 |
| 用 31 死亡沙漠 + 高回合 | **变异系 × 31 × 15** | 已验证可建 |
| 要"爆破玩法" | 爆破 14 回合 + 20 张固定图 | 模式 2 的地图池无法突破 |
| 用 910 玛雅逃亡 | 只有模式 132 的池含 910 | ct=1 不允许模式 132，**当前区服不可达** |

→ 用户想要的「20 回合 + 任意地图 + 爆破玩法」三者不可兼得，但**「15 回合 + 跨模式地图（31/921）」已经可以实现**。

### 12.6 封档结论（三轮实测 + 全表核验，2026-12-08）

**问题**：能否创建「20 回合 + 跨模式地图」的爆破房（raceType=2）？

**答案：不能。客户端侧不存在任何可行路径。**

四条独立证据链：

1. **配置层**（`channel_roomRule.json` 全表）：`ruleType=3` 全服并集 `1/3/5/7/9/10/11/13/14/15` —— **无 20**；爆破 7/9/10/11/13/14，上限 14。`ruleType=2` 上限 12 分钟 —— **无 120**。
2. **实测层**（25 频道 × 全 ruleType，两轮复现）：20 回合一律 `-8/2008`，跨模式图一律 `-7/2007`。
3. **现网层**（284 个活跃房间只读扫描）：无任何 >13 回合的爆破房；全服 3 间 `ruleValue=20` 全是 `raceType=5 + ruleType=1`（20 杀敌）。
4. **战斗层**（直连战斗服读 `method 12`）：`#4 winScore = ruleValue`，`#11` 是 `#4` 的镜像，**不存在独立于 ruleValue 的回合杠杆**。

**已封死的入口**：`createRoom`（全参数空间）、`updateRoom`、`createRaceRoom`（仅 4 字段容器，`room_source_model.py` 已证伪）、`fastJoinRoom`（无匹配不代建）、`gameLimitNumber`（服务端用 limitNumber 覆盖）、`roomDisplayId`（服务端自增）、`isUnlimitedSpeed`（被回写 false）。

**唯一未闭合点**：需要目标房的**计分板截图或 roomId** 才能判定它是"服务端运行时写入的特权房"还是"用户记成了 ruleType=1 的 20"。在此之前，任何客户端方案都无效。

**可用替代（已验证）**：变异系（119 变异进化 / 170 变异乱斗 / 134 次元异变）× **15 回合** × 地图 **31 死亡沙漠 / 921 沙漠2025 / 919 街区2024**，ch=74，limit=16，全部建房成功。

---

## 13. 复现端到端（合法上限）

```python
import os, sys
sys.path.insert(0, "ssjj-tool")
from protocol_client.session import LobbySession, fetch_lobby_page

page = fetch_lobby_page("29917423", os.environ["SSJJ_PASS"], 5)
lobby = LobbySession(page, server_name="联通二区")
lobby.connect()
try:
    lobby.get_channels()
    res = lobby.create_room(
        room_name="KB示例", race_type=2, sub_race_type=0, scene_id=921,
        game_limit=16, observer_flag=False, rule_type=3, rule_value=14, channel_id=74,
    )
    print(res["functionName"], res["parameters"][0])   # callBackJoinRoom 1
    lobby.leave_room()
finally:
    lobby.close()
```

---

## 14. 注意事项

- 4399 ptlogin 会限流：短时间内多次登录可能返回 `ConnectionResetError` 或要求验证码；间隔重试。
- 同一账号同一时间只保持一个大厅实例，避免互踢。
- 战斗服 `sign` 由登录服签发、与 roomId 绑定；直连战斗服只能用**真实票据**。
- 不要提交 `captures/`（含短期票据）、`_local/`、`quick_login.json`（含 DPAPI 加密口令）。
- 文档中的“实测”均指联通二区、普通账号、合法参数、建完即退。

---

## 15. 踢人与房间黑名单（客户端 / 服务端边界）

> 数据来源：`Lobby_70257ca1e7d3dd2b54496dc578d5096e.swf`（ZWS/LZMA，解压后 12,298,472 字节，103,090 条 ASCII 标识符）
> 解压方法：`lzma.LZMADecompressor(format=FORMAT_RAW, filters=[{id:FILTER_LZMA1, lc=3, lp=0, pb=2, dict_size=0x200000}])`，数据从偏移 17 开始，长度取 SWF 头 8..12 字节。

### 15.1 三条踢人相关回调（源码可证）

| 回调 / 命令 | 作用 |
|---|---|
| `callBackWasKickedRoom` → `KickedByRoomOwnerCommand` → **`WORD_83`** | 通知**被踢者自己**："房主已请您离开了房间" |
| `callBackUserWasKicked` | 通知**房内其他人**：某玩家被踢 |
| `callBackRoomBlackUser` → `BlackByRoomCommand` → **`WORD_53`** | **再次进房时**服务端拒绝："您不能加入已被踢出的房间" |

### 15.2 客户端命令表（源码可证）

```
lobby.controller.channel:
  RequireKickUserCommand      ← 发起踢人（房主）
  KickedByRoomOwnerCommand    ← 被踢处理
  BlackByRoomCommand          ← 黑名单拒绝处理（显示 WORD_53）
  OnJoinRoomCommand / UserJoinRoomCommand / UserLeaveRoomCommand
  RequireJoinChannelCommand / OnRoomNotExistCommand / TryToStartGameCommand
lobby.controller.channel.quickStartGame:
  BlackByRoomQuickStartCommand   ← 快速开始路径里的同名处理
```

请求侧相关标识符：`kickUser`、`kickRaceUser`、`kickEnabled`、`onBtnKick`、`onSureKicked`。

### 15.3 关键判断：黑名单在服务端，客户端没有本地列表

证据：

1. `callBackRoomBlackUser` 出现在**服务端回调清单**里（与 `callBackJoinRoom`、`callBackRoomFull` 同组），是 `joinRoom` 的拒绝回包。
2. `BlackByRoomCommand` 与 `WORD_53` 在常量池中直接相邻（`lobby.controller:BlackByRoomCommand.WORD_53`）——它是**展示**该文案的处理器，不是判定器。
3. **全 SWF 不存在**任何本地黑名单容器标识符（`kickedRoom` / `blackRoom` / `roomBlackList` / `bannedRoom` 均为 0 命中）。
4. **不存在** `blackByRoom` 之类的上行请求 RPC（0 命中）。
5. 本机 `%APPDATA%\Macromedia\Flash Player\#SharedObjects` 下无游戏 `.sol`（只有 `settings.sol`），说明没有落盘的本地黑名单。

→ **"被踢出后不可加入"完全由大厅服务端判定**，客户端只负责显示文案。
→ 因此客户端侧不存在"清除本地黑名单"这条路，**任何绕过都必须让服务端不返回 `callBackRoomBlackUser`**。

### 15.4 客户端唯一可控的五个方向（按可行性）

| # | 方向 | 说明 | 状态 |
|---|---|---|---|
| B1 | **房间重建换 roomId** | 黑名单若绑定 `roomId`，房主重开房就是新 id | 推断，待验证 |
| B2 | **`fastJoinRoom(race, sub, scene, pve)`** | 不指定 roomId，走参数匹配路径；若该路径不查逐房黑名单即可进 | **已确认签名**（4 参，回 `callBackFastJoinRoomIsFail`），黑名单行为待验证 |
| B3 | **`joinRoom` 传 `roomDisplayId`** | 服务端若按 `roomId` 查库，传 displayId 可能命中房间但不命中黑名单记录 | 推断，待验证 |
| B4 | **抢时序** | 踢出与写黑名单之间立刻 join | 推断，待验证 |
| B5 | **换 uid** | 黑名单若绑角色 uid，只能换号 | 由 B 组实验判定 |

### 15.5 需要双账号才能闭环的实验

单账号无法制造"被踢黑名单"状态（退房即销毁房间，且不能踢自己 `WORD_109`）。需要一个第二账号配合：

| 实验 | 目的 |
|---|---|
| E1 | A 建房 → 踢 B → B 立刻 `joinRoom(roomId)` | 确认拒绝回调是 `callBackRoomBlackUser` |
| E2 | 同上，但 B 用 `fastJoinRoom(race,sub,scene,pve)` | 验证 B2 是否绕过 |
| E3 | 同上，但 B 用 `roomDisplayId` 当 roomId 传 | 验证 B3 |
| E4 | A 退房重建（新 roomId）→ B 再进 | 验证 B1（绑定维度） |
| E5 | 隔 5/30/60 分钟再进 | 测 TTL |

脚本：`_goal_lobbytest/probe_kick_rejoin.py`（A 用 `SSJJ_PASS`，B 用 `SSJJ_PASS_B`）。

---

## 16. 房间密码爆破（joinRoom 判定式）

> 首次实测：2026-12-08，联通二区，目标「跨服高手 70 房」，密码 **12233**（已单发复核）。
> 全部结论均有实测支撑，脚本在 `_goal_lobbytest/`。

### 16.1 判定原理

大厅 `joinRoom` 的密码是**明文比对**，服务端用不同回调区分结果，因此构成一个干净的判定 oracle：

```
C→S  joinRoom [roomId, "密码"]
S→C  callBackEnterRoomPasswordFalse   → 密码错
S→C  callBackJoinRoom [1, RoomInfo]   → 密码对（已进房）
```

回包**不带回显、不带序号**，所以只能靠「顺序发、顺序收」把回包和请求对齐。

### 16.2 回包语义表（实测）

| 回包 | 含义 | 爆破时怎么处理 |
|---|---|---|
| `callBackEnterRoomPasswordFalse` | 密码错 | 继续 |
| `callBackJoinRoom [1, RoomInfo]` | **密码对** | 停止，取该槽位对应密码 |
| `callBackRoomFull` | 房间满员 | **密码校验不会发生** → 等有人离开再跑 |
| `callBackRoomBlackUser` | 被拉黑 | 无法进，换号 |
| `callBackRoomNotExist` | 房已解散/换房 | 中止，重新定位 |

> 房间列表用 `isEncrypt` 判断是否有密码（不是 `password` 字段，列表里 `password` 恒为空）。

### 16.3 性能（实测数据）

| 方式 | 吞吐 | 100 万组耗时 |
|---|---|---|
| 单发（发一条等一条） | 32 ms/次 ≈ **31 次/秒** | ≈ 9 小时 |
| **管道化** 一批 200 条不等回包 | 0.106 s/200 ≈ **1890 次/秒** | ≈ 9 分钟（仅短时可行） |
| 被动等断线再重连（初版） | **100–500 次/秒**（批量会被永久减半到 12） | 2.5 小时以上 |
| **主动重连 + 无批次延迟（推荐）** | **620 次/秒** | **约 30 分钟** |

**推荐参数**：`--batch 100 --delay 0 --reconnect-every 700`（实测 620 次/秒，跑 32,200 次仅 52 秒）。

**洪泛保护**：一次性突发 5000 条 → 服务端直接 RST（`WinError 10054`，发送中途被断）。
安全区间实测在 200 以内；超限后必须「断线重连 + 批量减半」。

### 16.4 四个必须避开的坑

1. **推送事件会打乱对齐（最致命）**
   频道会异步推送 `callBackAddRoom` / `callBackDeleteRoom` / `callBackChangeRoomData` / `callBackUserJoin` 等。
   这些**绝不能计入 join 回包槽位**，否则序号整体错位，报出来的"密码"是假的。
2. **断线后必须整批重试**
   一批发出去没收满对应数量的 join 回包 → 不能推进候选，要重连后用**同一批**重试。
3. **任何管道化命中都必须单发复核**
   `verify_pwd.py` 单发再验一次。本次 70 房命中后即做了三次单发复核（12233 ✅ / 555 ❌ / 000000 满员）。
4. **满员房无法爆破**
   `callBackRoomFull` 时服务端不做密码校验，必须先等空位。
5. **服务端限的是「速率窗口」，不是「绝对请求数」（2026-12-12 重新实测，修正旧表述）**
   旧记录写「单连接累计约 900 个请求后被 RST」——**不准确**。用真实密码房
   （`isEncrypt=True`，固定无效密码，只拿 `callBackEnterRoomPasswordFalse`）
   做管道化压测，实测（`_goal_lobbytest/pipe_bench.py`、`rst_probe.py`）：

   | 批大小 | 实际速率 | 结果 |
   |---|---|---|
   | 200 | 2210 req/s | **800 请求 → RST**（0.4s） |
   | 50 | 714 req/s | **950 请求 → RST**（1.3s） |
   | 10 | 165 req/s | **990 请求 → RST**（6.0s） |
   | 4 | 60.6 req/s | **2732 请求，45s 未断** ✅ |
   | 1（单发同步） | 30 req/s | **3000 请求，99s 未断** ✅ |

   **结论**：触发 RST 的是**瞬时速率**——>~165 req/s 时约 **800~1000 个请求**就被断；
   速率降到 **~60 req/s 以下**可长时间连续跑（实测 2732 请求/45s 无异常）。
   → 想跑满吞吐就必须**在 ~900 请求处主动重连**（旧策略方向正确，只是原因不是"绝对上限"）；
     想省掉重连开销则把速率压到 60 req/s 以内。

   **策略取舍**：60 req/s 稳定但慢（100 万组 ≈ 4.6 小时）；
   165 req/s + 每 ~900 请求重连一次，理论更快（≈1.7 小时），代价是每次重连要重新
   `fetch_lobby_page` + `connect` + `ensure_channel`（实测 0.3~1s），换算后需按实际重连耗时取舍。

### 16.5 候选顺序（6 位纯数字优先）

```
common（52 条常见弱口令：555/123456/000000/520520/…）
  → 1~5 位纯数字（111,110 组）
    → 6 位纯数字 000000~999999（1,000,000 组）
合计 1,111,163 组
```
经验：很多人用的是 4~5 位（本次 70 房就是 **12233**，5 位），所以不要只跑 6 位。

### 16.6 实测案例（两个房间，均已单发复核）

**案例 1：跨服高手 70 房**

| 项 | 值 |
|---|---|
| 频道 | ch=82（跨服高手频道） |
| roomId | `22654851527520` |
| displayId | 70 |
| 模式 | 爆破（raceType=2），scene=1，ruleType=3/13，limit=18 |
| isEncrypt | **True** |
| **密码** | **`12233`**（5 位） |
| 复核 | 单发 12233 → `callBackJoinRoom [1,…]`；555 → `PasswordFalse`；000000 → `RoomFull` |

**案例 2：跨服高手 42 房**

| 项 | 值 |
|---|---|
| 频道 | ch=82 |
| roomId | `22654851528303` |
| displayId | 42 |
| 模式 | 团队（raceType=3），scene=12，ruleType=1/100，limit=16 |
| isEncrypt | **True** |
| **密码** | **`32212`**（5 位） |
| 命中耗时 | **32,200 次 / 52 秒**（620 次/秒） |
| 复核 | 单发 32212 → `callBackJoinRoom`；32211 → `PasswordFalse`；000000 → `PasswordFalse` |

> 两次案例的密码**都是 5 位数**，且都落在「1~5 位纯数字」区间。
> 说明实战中 **5 位数字的命中概率远高于 6 位**，`--mode all`（common → 1~5 位 → 6 位）的顺序是对的，
> 若只跑 `numeric6` 会白跑几十万次。

### 16.7 脚本清单

| 脚本 | 作用 |
|---|---|
| `crack_room_pwd2.py` | **对齐安全版爆破器**（过滤推送、失败整批重试、批量自适应、命中即停） |
| `crack_room_pwd.py` | 初版（**有对齐缺陷，勿用**，保留作对照） |
| `verify_pwd.py` | 单发复核某个密码是否真能进 |
| `probe_pipeline.py` | 吞吐/洪泛阈值测试 |
| `find_room70.py` | 按 displayId / 房名定位目标房，列 `isEncrypt` |
| `probe_room70_pwd.py` | 确认加密状态 + 单发耗时 |
| `diag_selfjoin.py` | 房主自 join 行为诊断（自测用） |

> **已集成进工具箱（2026-12-09）**：
> - 后端：`ssjj-tool/toolbox/room_crack.py`（无界面依赖，`crack()` / `locate_room()`）
> - 界面：`ssjj-tool/toolbox/ui/pages/crack.py`（导航栏「密码房爆破」页）
> - 页面能力：账号/区服/频道/房号输入 → 定位房间 → 选候选顺序/批量/间隔/主动重连 → 开始/停止 → 进度四宫格 + 实时日志 → 命中自动填结果 + 单发复核 + 复制密码
> - 默认参数与 §16.3 推荐一致：`批量 100 / 间隔 0 / 主动重连 700`

用法：

```powershell
$env:SSJJ_PASS='...'
# 按 displayId 爆破（6 位优先，实际含 common + 1~5 位）
python _goal_lobbytest\crack_room_pwd2.py --channel 82 --display-id 70 --mode all --batch 100 --delay 0.05
# 复核
python _goal_lobbytest\verify_pwd.py 70 12233
```

### 16.8 已知限制

- **单账号无法端到端自测**：房主对自己房间发 `joinRoom` 不会走正常密码校验（`diag_selfjoin.py` 用于确认），要验证工具正确性必须另开一个号。
- 房主可随时改密码或撤密码（59 房在本次测试中就撤成了 `isEncrypt=False`）。
- 房间满员或解散会让整轮作废，需要重新定位。
- 高频请求会被 RST，必须保留降速与断点续跑。

---

*最后更新：2026-12-08（新增 §15 踢人黑名单边界、§16 房间密码爆破、§17 无客户端加入战斗）*

---

## 17. 无客户端加入战斗（纯协议进图）

> 实测：2026-12-08，目标「跨服高手 49 房」，**非房主账号**，房间已开局（status=2）。
> 结果：进房 → 拿票 → 战斗服接受 LoginData → 回 RoomData。**全程未启动游戏客户端。**

### 17.1 实测流程与结果

```
目标房: did=49 roomId=22654851528386  isEncrypt=False  status=2(已开局)  1/8人  房主=悲叹海

[1] joinRoom [22654851528386, ""]
    ← callBackJoinRoom [1, bean.RoomInfo]        进房成功（2/8）
[2] startGame []                                  ← 非房主也能拿票
    ← callBackStartGame → ip=gd196.ssjj.abd007.com port=1810
[3] TCP 连战斗服 + 发 method 2 LoginData(loginType=0)
    ← method=1000 (len 11)
    ← method=12  RoomData: #1 race=2003 #2 scene=12 #4 winScore=150 #9 playerNum=8
```

### 17.2 关键结论

1. **`startGame` 不只是"开局"，它同时是"再进战斗"**（官方 AS3 里就是 `LobbyLogic.reStartGame()`）。
   对局进行中（`status=2`）调一次就能拿到**新票据**，房间不用动。
2. **不需要是房主**。本次是普通玩家进别人已开局的房，同样拿到了票。
3. **不需要游戏客户端**。纯 Python 协议栈即可完成"进房 → 拿票 → 连战斗服 → 被服务端接受"。
4. 战斗服接受 `loginType=0`（Flash）会走完整握手并下发 `RoomData`；
   `loginType=2`（Fake）只回 method 1，不下发 RoomData（见 §9.1）。
5. **票据与 roomId 绑定**：`sign` 由登录服签发，只能用于该 roomId（§14）。

### 17.3 前置条件（缺一不可）

| 条件 | 说明 |
|---|---|
| 房间存在且未满 | `callBackRoomFull` 时进不去（§16.2） |
| 无密码，或已知密码 | 有密码先按 §16 爆破 |
| 未在该房黑名单 | `callBackRoomBlackUser` 会被拒（§15） |
| 房间已开局（status=2）或你是房主（status=0） | status=0 且非房主时 startGame 只会"准备"，拿不到票 |

### 17.4 脚本

`_goal_lobbytest/join_room49_battle.py` —— 改 `DID` 常量即可换房号，流程：

```
定位房 → 空密码进房（有密码则试常用口令） → startGame 拿票
        → TCP 连战斗服 → LoginData(loginType=0) → 读 method 12/3/44 → 报告
```

### 17.5 与「被踢还能进」的关系（推断，未验证）

既然**非房主也能靠 `startGame` 重取票据**，那么"被踢后重新进战斗"在协议层是通的 ——
前提是 `joinRoom` 那一步不被 `callBackRoomBlackUser` 拦（这是 §15 的未闭合点）。
换句话说：**卡点只在进房，不在进战斗**。进房一旦过了，战斗层每次都能重新拿票。

### 17.6 更正与边界（2026-12-08 复测，含房间玩家列表实证）

**先纠正 §17.1 的过度表述**：能拿到票 + 收到 RoomData ≠ 在他人画面里"进了游戏"。

**复测 A：`loginType=1`（Unity）**

```
发 LoginData(loginType=1) → 只回 method=1 → 服务端立刻断开
```
→ Unity 路径被拒。

**复测 B：`loginType=0`（Flash）**

```
1000 → 12(RoomData) → 3(OnGameinitData) → 44 → 127 → 1    完整握手
连接保持 40 秒未断，房间人数稳定 2/8
```
→ Flash 路径**握手完整且会话可保持**。

**复测 C：房间玩家列表（决定性证据）**

`joinRoom` 回包的第三个参数就是当前房间玩家列表，实测：

```
[0] characterId=1001617293273  playerName='悲叹海'      ← 房主
[1] characterId=1000947247122  playerName='单身且锄禾'   ← 测试账号（本机协议栈）
```
→ **大厅层面确实进了房**，且以角色名出现在玩家列表中，20 秒内人数稳定 2/8。

**结论（精确版）**：

| 层次 | 是否达成 | 证据 |
|---|---|---|
| 大厅进房 | ✅ | 玩家列表包含本账号；人数 1/8→2/8 稳定 |
| 拿战斗票 | ✅ | `callBackStartGame` 返回 ip/port/sign |
| 战斗服握手 | ✅（仅 loginType=0） | 收到 1000/12/3/44/127/1，会话保持 40s |
| **对局内可见实体** | ❌ | 不发送任何 `UserCmd`/初始化确认，服务端不会把该客户端作为活跃玩家复制给其他客户端 |
| Unity 客户端路径 | ❌ | loginType=1 被直接断开 |

**所以「纯协议进房」可行，「纯协议在对局里被看见」不可行** ——
后者需要实现完整的战斗客户端（输入指令、快照确认、握手后的加密/ACE 协商），是另一个量级的工程。

### 17.7 根因定位：对局在 UDP，TCP 只是控制通道（2026-12-08 dump 实证）

dump 战斗服登录握手五个方法的完整字段后，找到了卡点：

| 方法 | 内容要点 |
|---|---|
| `method 1000` | `#1 = -4509`（int64，疑似 connectionId/会话号） |
| `method 12` RoomData | `#18 = "gd196.ssjj.abd007.com$7360$22654851528386"` ← **端口 7360** |
| `method 3` OnGameinitData | `#1=12`；`#2` 角色名列表（police/type2/…）；`#3`/`#4` 武器名列表（deagle/ak47_glory/…） |
| `method 44` | `#1 = 0` |
| `method 127` | 空 |
| `method 1` | `#1 = 1`（登录成功） |

**关键**：票里给的是 **TCP `:1810`**（控制/登录），而 RoomData `#18` 里的 `host$**7360**$roomId` 才是**对局 UDP 端口**。

结论链：

1. `loginType=0` 的 TCP 握手只完成「登录 + 拿房配置 + 拿到职业/武器表」，**并不等于进入对局**。
2. 真正的玩家实体存在于 **UDP 会话**（`RawUdpSocket` 那一路），由客户端周期发送 `UserCmd` 驱动。
3. 本机协议栈从头到尾没有向 UDP 7360 发包 → 服务端没有该玩家的活跃实体 → 其他客户端画面里不会出现。
4. 这也解释了为什么房间人数是 2/8（大厅层面在房）但游戏里看不到人（对局层面无实体）。

**下一步（未做）**：向 `host:7360` 绑定 UDP socket，用 `connectionId`（method 1000 的 -4509，或服务端下发的正式 id）构造 `UdpPacket` 发送 `UserCmd`。
作弊 DLL 里 `BaseBattleServer::get_ConnectionId` + `RawUdpSocket::Send` + `UdpPacket::CreateUdpPacket` 正是这条链路（见 `re/阴翳1.1-逆向报告.md` §9）。

### 17.8 UDP 封包格式（源码可证）与手工发包失败原因

**`SSJJNetworking.Packet.UdpPacket.Pack()` 逆向结果（`re/peildump` 输出）**：

```
[0..4)  uint32 BE = 5 + bodyLen      // 长度域，不含自身 4 字节
[4..8)  uint32 BE = ConnectionId
[8]     byte      = MethodId
[9..)   byte[]    = body
```
`FinalLength = 9 + bodyLen`；`Unpack` 反向读同一布局（`_bodyDataLen = FinalLength - 5`）。

**UserCmd 的 MethodId（源码可证）**：`SendUserCommandSystem.SendUserCommands` 里

```
isTcp == true  → SendTcpData(31, bytes)
isTcp == false → SendUdpData(2,  bytes)     ← UDP UserCmd 用 method 2
```
`BaseBattleServer.SendUdpData(methodId, data)` → `CreateUdpPacket(ConnectionId, methodId, data)` → `_udpSocket.Send`。

**手工 UDP 发包实测（失败）**：

| 尝试 | 目标 | 结果 |
|---|---|---|
| method 0..12，空 body / 12 字节 body | `host:7360` | **全部无回包**（端口开着，但包被静默丢弃） |
| UDP 打到 TCP 同端口 1810 | `host:1810` | 立即 ICMP 不可达 → **UDP 1810 未监听** |
| connId 取 method 1000 的负值 / 0 / charId / roomId | `host:7360` | 均无回包 |

**结论**：UDP 端口 7360 是对的（不像 1810 会回 ICMP），但服务端对未登记的来源静默丢包。
说明存在**会话登记**步骤（服务端需先通过某个通道知道我们的 UDP 源端口，或 LoginData 的 `scenePort` 就是它），
在完成登记前任何 UserCmd 都会被丢弃。手工补这一步的性价比远低于直接拉起官方战斗端（§17.9）。

### 17.9 拉起本机官方战斗端（正在验证，未完成）

项目里 `protocol_client/battle_bridge.py::launch_unity_battle(cfg)` 可直接用官方 `callBackStartGame` 票据启动
`D:\SSJJ-4399\battle\5_64\SSJJ_BattleClient_Unity.exe`，由客户端自己完成 UDP 登记与资源加载。

**实测进度（2026-12-09）**：

| 项 | 结果 |
|---|---|
| exe 定位 / BootConfig 编码 | ✅ dry-run 通过（16 个参数，roomId/server 正确） |
| 启动进程 | ✅ 进程起来了（标题「生死狙击微端战斗」） |
| 战斗服 TCP | ❌ 到 `183.250.88.145:1810` 是 `CLOSE_WAIT`（被服务端断开） |
| 客户端画面 | ❌ **卡在加载 0%** |

**已定位的两个可疑点**：

1. **登录类型默认是 Fake**：`battle_bridge.battle_login_type()` 默认返回 **2（Fake）**，而 Fake 只回 `method 1`、不下发 RoomData（§9.1）。
   官方服要用 **1（Unity）**：设置环境变量 `SSJJ_BATTLE_LOGIN_TYPE=1` 或写 `%LOCALAPPDATA%\ssjj-toolbox\login_type.txt` = 1。
2. **`-npopen 1`**：nProtect 开启；`np_open.txt=0` 可关。

**更根本的限制（重要）**：本机测试用的都是**同一个账号**（29917423 / 角色「单身且锄禾」）。
用同一账号再起一个战斗端，服务端只会把它当成**同一个玩家**，表现为顶号（`CLOSE_WAIT`），
不可能变成"房间里的第二个人"。**要测试"被人踢 / 被踢后重进"，必须有第二个账号。**

### 17.10 官服进战斗的真正门槛：nProtect（2026-12-09 定位）

**客户端自己的日志（`D:\SSJJ-4399\battle\5_64\log\debug.log`）给出了完整证据链**：

```
GameController - Start Finish
BaseBattleServer - Connect To Server xm017.ssjj.abd007.com tcp 1810 udp 1810
RawUdpSocket - row udp address : 183.250.88.145
BaseBattleServer - Udp Bind Success, Now Try Connect Tcp.
TcpSocket - Connect Tcp Success! LocalAddress :192.168.1.179
ConnectToServerUtility - Connect Tcp,Now Send LoginData To Server,
    RoomId 22654851528386 UserId 1000947247122 TimeStamp ... Sign ... LoginType Unity
ERROR TcpSocket - tcp socket error, phase : EndReceive, msg : ReciveLen = 0     ← 服务端立刻关连接
```

**结论：不是"卡加载 0%"，是登录被服务端拒绝。**
0% 只是加载界面还在显示；实际上资源全部加载完了（`InitTables` → `InitConfig` → `GameController Start Finish`），
随后 `LoginData` 发出去，服务端 50 ms 内直接断开。

**另一个关键事实**：客户端自己连的是 **udp 1810**（与 TCP 同端口），不是 RoomData `#18` 里的 7360。
`BaseBattleServer - Udp Bind Success` 说明 UDP 只是本地绑定 + `connect()`，实际对局会话仍在 1810。

**已排除的变量（逐项实测）**：

| 变量 | 结果 |
|---|---|
| `battle_login_type` 默认 2(Fake) | 改成 1(Unity) 后日志里确认 `LoginType Unity` —— 仍被拒 |
| 退房后再启动（释放槽位） | 仍被拒 |
| 保留房间再启动 | 仍被拒 |
| 移走代理 `hid.dll` + `-npopen 0` | 仍被拒（`ReciveLen = 0`） |
| `login_id=5` | 仍被拒 |

**剩下唯一未解决的变量就是 nProtect。**

**历史代码（用户记忆中的"本地服能进"）**：

| 路径 | 作用 |
|---|---|
| `D:\code\sjsf\_work\launch_server_client.py` | **本地服入口**：起本地 C# 服（`SSJJ-Server`，TCP 27100 / UDP 27101），生成 `--la` BootConfig，再用**未修改的官方客户端**连上去 |
| `D:\code\sjsf\SSJJ-Server\` | 本地战斗服实现 |
| `ssjj-tool/protocol_client/gameguard.py`、`gg_host.py`、`_probe_npgg.py` | nProtect（npgg）驱动尝试：按序调用 npgg 导出序号，喂抓下来的 234 challenge |

**为什么本地服能进、官服不能**：本地服不校验 nProtect；官服校验。
用户当时的结论（"NP 心跳没解决，所以全部剔除"）与本轮日志完全一致 ——
**官服进战斗的硬门槛是 nProtect 会话，不是协议、不是票据、不是 UDP 端口。**

**可行路线（按代价排序）**：

1. **不进自建客户端**：让第二个账号用**官方启动器**正常进局（NP 天然通过），
   再用注入/抓包观察踢人回调（`callBackWasKickedRoom` / `callBackRoomBlackUser`）。测防踢只需要"两个真人"，不需要自建协议栈。
2. 继续攻 nProtect（`gg_host.py` 已有雏形），成本最高。
3. 退回本地服做机制验证（能复现踢人逻辑，但结论不能直接映射官服）。

---

## 18. 直连战斗端登录研究：登录已通、卡点在 234/npgg 应答（2026-12-10）

> 目标：不占房间名额、不经大厅房间界面，直连战斗服"协议登录后进战斗"。
> 结论：**登录本身已实测通过**（1000/12/3/UDP 全通），真正断线点是 234(GameGuard) 认证应答缺失。

### 18.1 实测：官方战斗端直连登录成功（10_64，s10 RPG 房，2026-12-10 13:27）

`battle\10_64\log\debug.log` 完整时序：

```
13:27:52 Unity 启动 --la(roomId=10835193268119, LoginId=16, ServerId=10, hallModeRuleId=2)
13:27:53,182 Connect Tcp Success (wh215.ssjj.abd007.com:1809)
13:27:53,184 Send LoginData LoginType Unity
13:27:53,261 PacketConnectionIdDataHandler 收到 tcp id -13040          ← method 1000 OK
13:27:53,279 OnGameinitDataHandler Receive Data,Loading.....             ← method 3 OK
13:27:53,705 P2PDataHandler Receive, Connect Udp For SnapShot            ← UDP 对局通道 OK
13:27:53,719 RaceType:10001 MapId:100001 开始加载                        ← RoomData/场景 ok
13:29:52,306 ReciveLen = 0                                                ← 119s 后被断
```

→ **"协议登录后进战斗"的登录环节已打通**，且加载已进行。断线在 119 秒（240∩ 234 判死窗口）。

### 18.2 根因：ExecuteGG 空桩 = 战斗端无人应答 234

源码（`Official/source`）：
- `GameguardDataHandler.Handle`（method 234）：
  - `type==1`（S2C_CHECK）→ `ExecuteGG.SendCSAuth3ToGameMon(ptr, size, 0)` 把挑战交给 GameGuard
  - `type==2/3`（认证失败）→ `Application.Quit()`
- `ExecuteGG` 在 release_2026_11_10（4399 平台）三个方法**全是空实现**。
- `OpenNp()` 只在 `PlatformConstant.IsTx(platform)`（qqltfk/3366/qqgame/tgp/iwan/website/xinyue/union）时 `AddComponent<ExecuteGG>`；
  **4399 不在列表** → 4399 战斗端不会走托管 ExecuteGG 组件 → 234 type1 收到后没人回。

→ 直连启动的官方战斗端（无 Flash 大厅/微端 GameGuard 会话时）对 234 零应答，
服务端 90s 检查 / 150s 判死（历史 GG 抓包：t1(80B challenge) → 60s 后 t3(4B) 判死，吻合）。

### 18.3 谁在正常流程里应答 234

- 官方架构：Flash 大厅/微端的 FakeGameNetworkStack 持有一条战斗连接并在 GameGuard 会话里
  应答 234（npgg −IPC→ GameMon −网络→ gameguard.issjj.com:2200 认证）。
- 我们直连脚本（battle_bridge stage1 Fake socket / 官方战斗端自身 TCP）没有该会话。
- 原生插件（SSJJ1Plugin.dll / WizzardEngine.dll / AccessProcessMemory.dll / 全部 Plugins\x86_64）
  均无 npgg/GameMon 引用 → 4399 平台 NP 不由战斗端原生插件加载。

### 18.4 本机 NP 组件现状（2026-12-10 诊断）

| 项 | 状态 |
|---|---|
| 内核驱动（旧系统） | `C:\Windows\System32\drivers\npggNT64.sys / npsc64.sys` **缺失** |
| `C:\Windows\System32\GameMon.des`（npggsvc binPath） | **缺失**（已从 GameGuard 目录补齐） |
| 驱动服务 npggNT64 / npsc64 | 已按副本登记，StartService **577 签名失败**（.des 是 GUI EXE，不是真驱动；真驱动在 `.erl` XPACK 加密包里由 npgg/升级器运行时自解包安装） |
| npggsvc | DEMAND_START / STOPPED；启动需管理员 |
| GameGuard 目录 | `npggNT(64).des、npsc(64).des、GameMon(64).des、npgmup.des、*.erl` 齐全（全部 GUI EXE，真驱动加密在 .erl） |
| 用户内核驱动 | `DsmFxHost`（Drive.vmp.sys，`\\.\DSFXZA`）**Running** —— 用于环境护身/过检测，替代不了真 GameGuard 认证 |

### 18.5 达成"直连进战斗存活"的两条路径

**路径 A（战斗进程内建真实 GameGuard 会话 + 接管 234）**
1. 管理员上下文：npggNT64.des 在战斗进程内加载后自解包 `.erl` → 安装真驱动（npggNT64.sys/npsc64.sys）→ 起动 npggsvc + GameMon(64).des → GG 服务器认证。
2. 注入载荷 patch `ExecuteGG.SendCSAuth3ToGameMon`：把收到的 CSAuth3 payload 转交给已加载的 `npggNT64.des` 序数导出（gg_host 的 `ordinal3` 调用已实现此调用约定）。
3. npgg 完成认证后由 loader 回 type4/5 心跳（gameguard.py 的 relay/pipe 通道复用此管道）。
- 依据：gameguard.py 已实现 `_relay` → `gg_host.feed_csauth` → 管道/序数；框架齐备，缺的是 npgg 会话真实起来。

**路径 B（定位官方 234 应答宿主，挂边观察）**
- 用官方完整客户端（WDlauncher→Flash 大厅→进房开局）作为基线，挂 battle_bridge/loader 旁路抓 234
  双向流量，确认应答进程与报文，为准确定制路径 A 的挂载点提供现场证据。
- 不占账号、不碰私服。

### 18.6 待办

- [ ] 提供 SSJJ_PASS（测试号 29917423）→ 用 `launch_battle_by_ticket.py --go + loader注入 + npgg 会话` 做一次官方直连存活验证
- [ ] 管理员上下文跑通 npgg 自解包驱动 + npggsvc + GameMon（已部署 _gg_deploy*.ps1 / _gg_prepare.py）
- [ ] patch GameguardDataHandler.Handle 或 ExecuteGG，把 234 CSAuth3 喂给 npgg 会话并回心跳
*最后更新：2026-12-10*

### 18.7 突破：234 挑战可离线应答（2026-12-10 验证，无需 npgg/GameMon）

用工作区已抓到的真实 234 挑战包直接喂 `protocol_client/csauth3.py`：

```
234_20261202-190920-505867_t1.bin  76B magic=001E seq=1 msg_cnt=3 flags=0002 crc1_ok=True first=True
234_20261202-193629-886867_t1.bin  60B 同上（首包形态）
234_20261203-132927-457330_t1.bin  60B 同上
234_20261203-135526-457858_t1.bin  76B 同上
```

- **服务端每次 234(type=1) 的挑战都是独立的"首包"**：`derive_k(0)=0x91284712`
  能解出头（magic 0x001E / flags 0x0002 / crc1 校验通过）。
- 客户端应答固定 28B：`0C472…144 + 8×00 + CRC2=0 + CRC1=EB0B`，
  `build_reply(payload, 0, 0)` 逐字节生成（与看雪 thread-292371 示例一致）。
- **结论：234 心跳全离线可做，与 npgg/GameMon/GG 服务器无关。**
  之前"必须 npgg 会话"是过度推断；真正被踢是因为应答没接进去
  （官方 ExecuteGG 空桩 + 我们没 hook + gameguard.py 默认 observe 不回包）。

落地方式二选一：
1. **战斗端注入**：patch `GameguardDataHandler.Handle`（method 234）或
   `ExecuteGG.SendCSAuth3ToGameMon`，拿到 CSAuth3 payload 后
   `build_reply(payload,0,0)` → `battle_apc(234, "<i 5"+reply)` 回 type5。
2. **Python 协议栈**：`SSJJ_GG_MODE=csauth3` → gameguard.handle 自动离线应答
   （代码已就位，把默认 observe 改成 csauth3 即可）。

> 单包异常：234_20261203-134329 解出乱 magic —— 该样本可能是分包/类型码偏移
> 不同，非主流，不影响上述结论。

### 18.8 外部资源
- 看雪「GameGuard NP CS_Auth3协议」 thread-292371（协议依据）。
- 公开接口 battleteams.gabrieltenshi.com（玩家自维护，与官方无关）——待核对具体端点。

### 18.9 直连战斗端完整链路打通（2026-12-11，battle_enter_mitm.py 官服实测）

**结论先行：官服"协议登录→直连战斗端→存活"整条链已验证可通，且可直接进图（观战位）。**
"不占房间名额"的路径在服务端判定上**不存在"退房即幽灵"**——详见下方实验 4。

**链路（官方三件套，缺一不可）：**
```
1. 大厅连接：joinRoom(占位) → startGame(拿票 ticket[roomId/serverIp/serverPort/timestamp/sign])
2. Stage-1 Fake 预登录（battle_bridge.pre_handshake_battle_server）：
   loginBattle(battle_flag=1) 拿 micro_json → 直连真服发 LoginData(Fake type=2)
   → 真服回 method1 CallBackLoginData res=True（受理）；保持此连接 = BattleLink
3. Unity 战斗端启动：LoginData(Unity type=1) → 真服回 method 1000/12/3/242/44 → 进图
```

- **必须三步全走**：只发 Unity 登录（跳过 Step-1 预登录）→ 真服回 `method1 res=0` 拒绝。
- **Stage-1 受理要求角色在房间成员表**：拿票后立刻 `leaveRoom` 再预登录 → `res=False`。
- **UDP 必须本地 NAT 转发真服**：`udpPort = tcpPort + 150`（官方 GetServerInfo 同源）。
  之前把 `battle_server_udp_port` 直接设 serverPort 本身 → 战斗端 UDP 发错端口 →
  P2P/快照连不上 → **加载卡 99% → 约 120s 被服务端超时踢**。补 `udp_nat()` 后进图正常。

**观测到的进图全流程（5_64 debug.log 对照 10_64 基线）：**
- `StartStageEnum.*：ApplySetting → InitEntities → InitTables → InitConfig → LoadStart → LoadMap → LoadBudnles → LoadAssets → LoadEffects → LoadBattle → GameStart`
- `P2PDataHandler Receive, Connect Udp For SnapShot` + `SnapshotPacketHandler Have Received Snapshot` = 进图完成信号。
- 234 仍会来：约 55~97s 真服向 **Stage-1 连接**下发 `method=234`，csauth3 离线应答 type5（41B）后**未被判死**（不再 Application.Quit）。

**实验 4（幽灵位=退房必断，2026-12-11）：**
正确时序应是「完全进图稳定后（method44 BATTLE_UP）再 leaveRoom 摘名额」。
实测：BATTLE_UP 后一调 `lobby.leave_room()`，**1 秒内 Stage-1(BattleLink) 与 Unity 战斗连接全部被服务端切断**
（relay `peer_closed` + 战斗端资源卸载 LogOut）。
=> 房间成员表 = 战斗会话存活锚；**离开成员表 = 踢出战斗**，服务端不存在"退房后战斗照常"。

**所以"不占名额"只有两个真实形态：**
1. **观战位**：`observerFlag=True` 建房 = 16 战斗位 + 2 观战位（§12.7），
   玩家占观战席进战斗不占战斗名额（keep_room 全程 + 完整三步链 = 直接进图观战位）。
2. **冒险/PVE 模式**（race=10001 工业区等，§OTHER）：从 hall 状态直接拉战斗，不过 player 房间名额
   （同 10_64 基线那次打满 119s 正常 `GameWinDataHandler LogOut` 结算，非 NP 击杀）。

### 18.10 秒重连 = MITM 层透明续连（2026-12-11，RelayLink 官服实测）

**「断线重连」不应是重载一遍，而应是无感续连**：Unity 进程、地图、已加载资源全保留。

- 官方战斗端断线后 `TcpSocketDisconnect` 只在 `_isKill=true` 才卸载进程；正常断线本应走
  `BattleServerReConnectSystem`（快照 2s 未收 → 标记断线 → ReLink 倒计时 10s），
  而生产端 BaseBattleServer 的重连协议 = **重连 TCP → 重发 `ServerTcpMethod.Login(2)` →
  服务端回 `1000(TcpConnectionId)` → 更新 ConnectionId 继续**（不重发整套 12/3/44 初始化）。
- 关键常量：`ServerTcpMethod.Login=2 / LoadingSuccess=3 / DisConnected=4 / UdpReconnect=7 /
  continueBattle=39 / TestLoginUniy=32`（32 = RoomId==0 的无房直连入口）。
- **RelayLink 实现**（battle_enter_mitm.py）：
  - 首个 C→S 的 Login(2) 帧缓存 `self.login_frame`；
  - `conn`(战斗端) 永不感知断线；只有 `up`(真服) 断开时自动重建 + **重放登录帧**；
  - 服务端把续连接当原会话：只回 1000，战斗端无感接续；
  - `method330`（疑似服务端踢人/未知信令，战斗端无对应 handler）在 s2c 侧拦截，不转发。
- **测试结果**（ch74 对局中房，keep-room）：中途真服断一次 → `[relink] 重放登录帧 78B →
  up 重建 attempt=1`，战斗端 debug.log **全程无 ReciveLen=0/无 socket error**，
  直到对局自然打完 `13:21:38 GameWinDataHandler Game Over LogOut`。
  → 对局被完整保下来，秒重连成立（不是重载）。

> 备注：`method330` 历史断线前都会出现（如 12:16:27 断前、09:55 断前），现被视为踢人/对局信号拦截；
> 但若 330 是「服务端对局结束」的正式通知，拦截后会等到服务端直接 RST 才续连——继续观察是否影响结算。

### 18.11 秒重连连通三件套：完整握手重放 + 重初始化排水（2026-12-12 实测通过）

§18.10 的"只重放 Login(2)"只在一部分场景成立。2026-12-12 复测把剩余两个缺口全定位并补上了。

**缺口 1：重连后服务器要的不是"重放 Login"，而是整套握手序列。**

真服 TCP 被 RST 后重建连接，重放 `Login(2)` 时服务器把这次当**新登录**，回
`1000 / 12 / 3 / 44 / 127 / 1` 完整初始化。此时它**不再推业务帧**，直到客户端发
`ServerTcpMethod.LoadingSuccess(3)`（= 官方 "我加载完了"）。

实测对照（同一房间，55s 处人为掐断 up）：

| 重连时发送 | 服务器后续行为 |
|---|---|
| 只 Login(2) | 回初始化 → 之后 **90s 零业务帧** → 判死 |
| Login + 8 帧 `23` 确认 | 同上，**90s 零业务帧**（缺 140/3 照样不动） |
| **Login + 完整握手序列（23/140/23/23/3）** | **立即续推业务帧**（24/8/6/61/56/66…）✅ |

→ 必须缓存并重放 **login 之后到首个业务帧之前的全部 C→S 帧**（实测 5 帧：
`23 LoginSucc / 140 config / 23 getRoomInfo / 23 / 3 LoadingSuccess`）。

**缺口 2：排掉服务器重发的重初始化帧，否则战斗端二次初始化卡死。**

重连被当新登录 → 服务器重发 `12/3/44/127/1/111/9/30/232…`。战斗端 `conn` 从未断过，
若把第二套 `44(GameServerSetup)` 透传进去，战斗端状态机重置 → **画面卡死**
（实测 8s 注断时必现）。

对策（RelayLink 内 `drain_init`）：
- 重连成功即置位 `drain_init=True`；
- s2c 侧对 `INIT_FRAMES = {1,3,9,12,30,44,45,46,111,127,232,242}` 一律丢弃；
- `1000(TcpConnectionId)` **放行**（官方续连靠它更新连接 ID，轻量安全）；
- 首个非初始化帧（业务帧）到达 → `drain_init=False`，恢复正常透传。

**最终验证（ch74 did=17 变异战，55s 处人为掐断 up）**：

```
942.2  业务帧 method=66 正常
[fault] 注入断线 55s → 掐断 up
942.8  [relink] 重放登录帧 78B + 初始化握手序列 5 帧（23/140/3）
942.8  [s2c] 1000 → [drain] 丢弃 12/3/44/127/1/111/9/30…（战斗端无感）
942.8  [drain] 首个业务帧 method=21 → 排水结束
942.8~968.8  业务帧持续流动 26s（24/8/6/61/56/66/18/4/13）
968.8  method=5(Win) 正常对局结算
```

→ **客户端进程/地图/资源全程未重载，对局继续到自然结算**。秒重连成立。

**配套参数**（`battle_enter_mitm.py`）：

| 参数 | 作用 |
|---|---|
| `--breakup-ms N` | 进图后 N ms 人为掐断 up，用于可复现验证秒重连 |
| `--hb-ms N` | 周期重发 `method 3` 保活（默认 20000，0=关） |
| `--dump-dir DIR` | 落盘 method 3/13/12/232/44/242 完整帧，供字段分析 |

**未决问题**：服务器对"长时间无业务上行"的连接存在 **~113~120s 主动 RST 清场**
（三次复现：113s / 115s / 117s；断开前最后一帧均为它自己发的 `24 Ping`，无任何预警）。
`--hb-ms` 重发 `method 3` **未能**阻止该清场（实测仍 117s 断），说明它计的不是简单
"上行间隔"。当前可用对策：**在 ~110s 前主动触发一次 `--breakup-ms` 式注断完成续连**，
或用秒重连机制自然吸收（见 18.11）。

**Stage-1 预登录是硬前提**：预登录失败（DNS 抖动 `gaierror 11001`、房间已散、票据失效）
时 Unity 必然被真服拒（`method1 res=0`，body `080112020800`）。脚本已改为**直接作废本轮并重试**，
不再白拉一次 Unity 进程。

### 18.12 定论：Stage-1 会话 TTL ≈119s（2026-12-12 全量取证，推翻 §18.11 的乐观结论）

> §18.11 记录的「秒重连连通」只覆盖了 **TCP 层**：服务器确实接受重放登录+握手并续推业务帧/快照。
> 但**战斗端自身的状态机无法恢复**，因此玩家看到的是「一直卡在断线重连」。本节给出真正原因。

**取据方法**：`SSJJ_STAGE1_DUMP=1` 把 Stage-1 收到的每一帧（method/len/body hex/相对秒）写入
`%LOCALAPPDATA%\ssjj-toolbox\local_client_protocol.log`。

**一次典型会话的完整帧序列**：

```
t=2s   199 setBattleRaceType / LoginSucc / getRoomInfo     （战斗端经 UnityProxy 通道发起）
t=4s   199 getFriendlyFlag × 12
t=16s  330 心跳（len=3，空 body）→ 应答成功
t=23s  199 getFriendlyFlag
t=42s  199 getFriendlyFlag
t=76s  330 心跳 → 应答成功
t=92s  234 GameGuard 挑战（len=69/85）→ csauth3 应答 41B 成功
t=119s 199 GAME_CLOSE（res=false）→ 断开
```

**关键事实**：

1. `method 330`（len=3、空 body）是 Stage-1 的保活心跳，约每 60s 一次，**必须回**
   （回 `battle_apc(330, b"")` 即可；不回会在第二次心跳后约 2s 被 GAME_CLOSE）。
2. `method 234` 的 GameGuard 挑战 `csauth3.build_reply` 离线应答**确实被服务器接受**
   （trace 显示 `gameguard=csauth3:replied:41B`），不是踢人原因。
3. **即使 330 与 234 全部正确应答，服务器仍在约 119 秒发 `GAME_CLOSE(res=false)` 并断开。**
4. TTL 极稳定：实测 `119 / 119 / 119 / 108 / 119` 秒。
5. Stage-1 断开后连带断掉战斗主连接；此时 MITM 重连虽能续上 TCP，
   但**战斗端已进入暂停态（UDP 上行归零）**，画面永久停在"断线重连"。

**所有绕过尝试（均实测失败，勿重复）**：

| 尝试 | 结果 |
|---|---|
| 330 心跳应答 | ✅ 应答成功，仍 119s 被踢 |
| 234 GameGuard 应答 | ✅ 41B 被接受，仍被踢 |
| 完整握手序列（23/140/23/23/3）重放 | ✅ TCP 续连成功，战斗端仍暂停 |
| `continueBattle(39)` 续连帧 | ❌ 服务器仍按"新登录"重发整套初始化 |
| 拦 `3`(OnGameInit) | ❌ 战斗端状态不同步，UDP 上行归零 |
| 全透传初始化 | ❌ `OnGameinitDataHandler` → `GoToBattleLoading()` 重新加载地图（日志可见 LoadStart/LoadMap/LoadAssets） |
| 放 `UseTcp.txt` 强制 TCP 快照 | ❌ 服务器仍按 UDP 推送，快照彻底断流 |
| UDP 端口自愈（按 PID 反查端口） | ✅ 端口正确（app_addr 与实际一致），战斗端仍主动停发 |
| TTL 前重建 Stage-1 续命 | ❌ 重建成功但**触发会话清理**，主连接被提前断掉 |

**结论**：服务器对 Fake 预登录会话设了 **≈119 秒硬 TTL**，到期必清，协议层无法延长。
唯一可用形态是**到期后自动重开新局**（重新拿票 → 新 Stage-1 → 新战斗端），
代价每 ~2 分钟重载一次；MITM 内部"续连"不能让战斗端恢复操作。

---

## 19. StrikeGod 启动器逆向：登录协议与官方同源（2026-12-12）

对象：`C:\Users\Administrator\Downloads\StrikeGodSetup.exe`（214068 B）+ 已安装产物
`%LOCALAPPDATA%\StrikeGod\client\`。

### 19.1 结构

| 部件 | 说明 |
|---|---|
| `StrikeGodSetup.exe` | x64 原生下载器（clang/mingw 编译，导入 `WINHTTP`/`bcrypt`）。只做更新：`https://cdn.4399ssjj.com/s4/unity64/update.php?query=version`、`%s/md5.list`、`%s/0.0.0.000-%s.patch` |
| `client\StrikeGodLauncher.exe` | 启动器（同样只做更新/拉起） |
| `client\lobby\AirLobbyPreloader.swf` | **大厅主程序**，ZWS(LZMA) 压缩，解压后 1526103 B |
| `client\lobby\META-INF\AIR\application.xml` | 标准 AIR 描述（id=StrikeGodLobby，内容=AirLobbyPreloader.swf） |
| `client\unity-engine\`、`unity-cache\` | 战斗端（复用官方 Unity 客户端） |

ZWS 解压配方（`_goal_lobbytest/swf_unpack.py`）：header 8 字节后偏移 **12** 起是 5 字节 LZMA props，
数据从 17 起；`lc=3 lp=0 pb=2 dict=2MB`。

### 19.2 登录协议 = 4399 官方协议（不是私有协议）

SWF 字符串实证：

- `common.net.APC` —— 与官方大厅同一个 AMF3 网络库
- `login:LoginProtocol` / `LoginManager` / `LoginLogic`
- 方法名：`requestLogin` / `checkLogin` / `sendLoginSuccess` / `loginSuccess` /
  `loginFail` / `setLoginData` / `showReloginAlert` / **`parseLoginServerPortList`**
- 错误常量：`closed_by_loginServer` / `connect_to_loginServer_error` /
  `ID_LOGIN_CONNECT_*`
- `User-Agent: StrikeGodLobby`

### 19.3 关键证据：它缓存的 LOGIN_SERVER 就是官方登录服

AIR SharedObject `%APPDATA%\StrikeGodLobby\Local Store\#SharedObjects\*.sol`（AMF3）实测内容：

```
Lobby_10_rental_preview.sol:
  LOGIN_SERVER = server.9tc-bj-055.4399ssjj3.com:2000
Lobby_1_rental_preview.sol:
  LOGIN_SERVER = server.-s1d.4399ssjj3.com:2000
AirLobbyPreloader1\Lobby_5_2346645125.sol:
  LOGIN_SERVER = server.9tc-gz-076.4399ssjj3.com:2000
AirLobbyPreloader8\Lobby_12_2648199578.sol:
  LOGIN_SERVER = server.9tc-gz-211.4399ssjj3.com:2000
```

**DNS 核对**：带 `9tc-` 前缀的域名当前**已无 A 记录**（缓存过期）；去掉前缀的
`tc-gz-076.4399ssjj3.com` 解析到 `43.136.63.76`，`:2000` 与 `:2002` **均 TCP 可达**，
连上后服务器**不先发包**（等客户端发 `getUserCharacterState`/`loginV3`）——即官方大厅登录服的标准行为。

`.sol` 中**没有** token/password 字段，只有 `LOGIN_SERVER`/`HALL_SERVER`/
`LASTLOGINTIMESTAMP`/`RECOMMEND_BUY` 等 UI 状态 → **账号凭据不缓存，每次仍需登录**
（`rental_preview` 表明它是账号租赁平台，凭据由它自己的后台下发）。

### 19.4 结论与已落地改造

- StrikeGod **没有私有登录协议**，就是官方 APC + `loginV3`；我们工具箱原本已实现同一套。
- 它唯一值得抄的点：**把登录节点缓存下来直连**，省掉每次的节点发现（一次 HTTP + DNS）。

已改造 `protocol_client/session.py`：

| 新增 | 作用 |
|---|---|
| `LobbySession(..., endpoints_hint=[(host,port),...])` | 直接指定登录节点，跳过 `hall_config.xml` / `endpoints(resurl)` |
| `load_cached_endpoints()` / `save_endpoint(host,port)` | 登录成功后把可用节点写入 `protocol_client/captures/lobby_endpoints.json`（去重、置顶、最多 6 个） |
| `connect()` 两阶段 | 先试缓存节点；**全部失败自动回退**节点发现，不会因缓存过期而登录不了 |

实测：

```
第 1 次：节点发现 → 登录成功 → 缓存 [["tc-gz-076.4399ssjj3.com", 2000]]
第 2 次：[login] 使用缓存登录节点 1 个: tc-gz-076.4399ssjj3.com:2000   ← 直连生效
```

---

## 20. 准星与手感设置（2026-12-12 逆向 + 实测）

### 20.1 准星在客户端里的实现（源码实证）

| 位置 | 作用 |
|---|---|
| `Assets.Sources.constant.CrossColor` | `Colors[4]`：绿(0.07,1,0) / 黄(1,0.99,0) / 红(0.95,0.31,0.31) / 青(0,0.85,1) |
| `Assets.Sources.Config.ConfigData` | 字段 `CrossColorIndex` / `CrossTypeIndex` / `StaticCross` |
| `Assets.Sources.Config.GameSetting` | `PlayerPrefs.GetInt(fieldInfo.Name)` 读取，**key 名 = 字段名** |
| `Assets.Generated.Table.WeaponCrossTable` | CSV 表 `WeaponCross`，含 `SpecialCross`(None/Normal/Weapon/Dangong/Mech)、`SniperCross`(Awp/Normal/Weapon/Gold/Dsr/G36c/Special/Mp5sd6Devil/JusticeFromAbove/AwmStrike/Mech) |
| `Ui.ViewModel.Common.CrossViewModel` | 准星由 UGUI 的四条线(`_oLu/_oRu/_oLd/_oRd`) + 中心点 Image 组成，`_oType1~5` 是 5 种样式 |
| `Ui.Model.common.CommonCrossModel.SetColor()` | 用 `CrossColor.Colors[Get_uiCross_CrossColor()]` 给各部件上色 |

**结论**：准星是纯客户端 UGUI 渲染，颜色/样式来自本地设置，**与服务器无关**，改本地即生效（重启后）。

### 20.2 设置实际存储位置（Windows）

`HKCU\Software\Wooduan\生死狙击微端战斗`，键名格式 `<字段>_h<hash>`，
另有 `<字段>Version_h<hash>` 版本号（版本不符会被游戏丢弃重置）。

实测存在的准星/手感键：

```
CrossColorIndex_h3940072600 = 0      CrossColorIndexVersion_h4221236450 = 0
CrossTypeIndex_h2528895293  = 4      CrossTypeIndexVersion_h4224869223  = 0
StaticCross_h2593916867     = 0      StaticCrossVersion_h1253045593     = 0
Weapon1Offset_h3190576315 .. Weapon4Offset_h3839052030    （武器视角偏移）
DamageAlpha / DamageSize / DamagePercentage / DamageUpMove / DamageShowLevel
PVPHitTextShow / OpenBulletBlood / OpenBulletHole / OpenBulletRail
MouseSensitivity / MouseSmooth / MouseSmoothSwitch / MouseReversal
```

### 20.3 已落地工具

| 文件 | 说明 |
|---|---|
| `toolbox/crosshair.py` | 21 个字段的读写（`read_all` / `write_field` / `write_many`），写值时把 Version 键归零避免被丢弃；CLI: `python crosshair.py set CrossColorIndex 2` |
| `toolbox/ui/pages/aim.py` | 工具箱「准星与手感」页：颜色下拉+色块预览、样式索引、静态开关、武器偏移×4、命中反馈×9、鼠标手感×4，含「读取/应用/恢复推荐值」 |
| `ui/main_window.py` | NAV 增加 `("准星与手感", "准星", "aim", ...)` 并注册 `AimPage` |

**注意**：写入后需重启战斗端；若玩家随后在游戏内「设置」里再保存，会以游戏内为准覆盖。

### 20.4 密码房"绕过密码"结论（同日实测，8 种变体全部失败）

| 变体 | 结果 |
|---|---|
| `joinRoom` 空密码 `""` / `null` / `" "` / 用房号当密码 | `callBackEnterRoomPasswordFalse` |
| `joinRoom` 只传房号（少参数）/ 密码传数字 `0` | 服务器不回包（超时） |
| `changeGameToObserver`（观战，无密码参数） | 超时（需已在房内） |
| `getRoomInfo [roomId]` | 超时（该 RPC 不在频道连接上） |

另外检查房间列表 `bean.ClientRoom` 全部 36 个字段——**没有 `password`**，密码不泄露。
→ **服务端密码校验是硬校验，只能爆破或社交获取，无法协议层绕过。**

*§20 记录：2026-12-12*

## 21. 观战小号聊天中继与协议跟房（2026-12-25 实测）

> 本节记录当天完整实测与纠错。关键结论以官服实包为准，推翻了早期「观战只能收到自家阵营」「聊天必须走战斗服 mid 199」等推断。

### 21.1 观战席如何进入与确认

- 进房：`joinRoom [内部roomId, 密码]`，成功回 `callBackJoinRoom [1, RoomInfo, 成员数组]`。显示房号（如 52、54）不是内部 `roomId`；必须先从频道房间列表按 `roomDisplayId` 映射，再 `joinRoom`。同显示号可能跨频道重复（82 与 74 均存在 52 号房）。
- 切观战：`changeTeam [1, True]`，服务端回 `callBackChangeTeam [characterId, 1, True]`。注意 `changeGameToObserver []` 在未进房时会超时；必须先 `joinRoom`。
- 观战身份：`callBackChangeTeam` 第三个参数为 `True`；`room_users` 中对应成员 `observerFlag=True`。`joinRoom` 额外参数（`[rid,'',True]` 等）仍不被接受（§12.7）。
- 实测样本：联通二区 82「跨服高手频道」显示 52 房，内部 `roomId=22655027726691`，密码 `222`，`callBackChangeTeam [1000921282987, 1, True]` 确认观战。另一次 54 房内部 `roomId=22655027726300`，同样确认。

### 21.2 战斗聊天真正走大厅 `channel`，不是战斗服 mid 199

- 观战小号进局后，局内全体聊天由大厅频道连接推送：`callBackAddBattleMessage(xml)`。
- 官服 Flash 端处理函数 `ServersLogic.callBackAddBattleMessage`（`_analysis/lobby_src/scripts/lobbyNet/logic/ServersLogic.as:1250`）先解析 XML，再调用 `gameProxy.callShootFunction("packetBattleChatMessage", ...)` 把聊天交付给战斗端显示。我们的 Python 小号复刻的正是这一步。
- 实测成功路径：小号 `joinRoom` → `changeTeam [1, True]` → 频道 `startGame` 领取 `callBackStartGame` 票据 → 纯协议无头进入对局（不启动 `SSJJ_BattleClient_Unity.exe`）→ 保持大厅 `channel` 连接 → 收到 `callBackAddBattleMessage battle_all '游退点早得记' '111'`。
- 反例与边界：
  - 仅挂等待房观战位、不发 `startGame` 绑定对局时，150 秒监听内未收到 `111`。
  - 只保持 Stage-2 战斗连接时，大厅侧 `inGameServer` 标记会落回 `False`，大厅聊天广播停止。
  - 因此观战小号要保持 Stage-1 锚连接 + 定期 `startGame` 续票（约 108 秒），使大厅侧持续认为它处于对局中。
- 战斗服 mid 199 `packetBattleChatMessage` 是战斗端显示链路；观战小号的可用来源是**大厅 channel 的 `callBackAddBattleMessage`**。模式一将 XML 转成 Method 199 注入大号 Unity 画面，模式二通过 HTTP/SSE 转出给 FRP 远端用户。

### 21.3 观战位收消息范围（纠正：能收到对面阵营发言）

- 用户实测：观战小号确实能把**对面阵营的发言**转出来；之前误以为只收到自家阵营，是因为转出的聊天没有标注阵营前缀，视觉上与队友消息混淆。
- 聊天 XML 字段只有 `from`、`fromCid`、`type`、`body` 等，**不含「敌方/我方阵营」标签**。
- 因此不能按 `teamId=-1` 静态推断「观战收不到任何阵营消息」。以实测为准：观战位在绑定对局后可以看到全员/阵营广播，只是缺少阵营标签。
- 后续若需加阵营标签，优先检查原 XML 是否带阵营字段，或用 `room_users` 中 `fromCid` 对应的 `team` 反查；两者均需实包验证。

### 21.4 跟房状态机与大号自动退房

- 大号进战斗后，`seamless_proxy.py::_leave_lobby_room_once()` 会自动发大厅 `leaveRoom` 释放房间位，此时 `main.joined_room=False`，但大号仍在战斗服中。
- 因此 `observer_follower.py::_main_room()` 在大号 `joined_room=False` 时必须继续从 `battle_bridge.cfg.room_id` / `_last_ticket.roomId` 取回原房间；只有 `_main_in_battle(main)` 为假且已退房时才让小号退房。
- 观战小号票据重试：进行中观战位有时 `request_rejoin_ticket` 会错过 `callBackStartGame`，需补发频道 `startGame` 并轮询读取 `callBackStartGame`（最多 3 轮、每轮 4 秒）。

### 21.5 聊天署名、发消息与假回显

- 发消息仍由登录连接身份决定：小号发 `createBattleMessage`，官服按小号会话署名，无法把 `from` 改成大号。正文显式带真实发言者，例如 `队友甲说：123` 或 `昵称(游戏ID)说：123`。
- 大号退房后自己的发言走独立聊天服 `rpg2:sendMessage`（`send_rpg2_battle_chat`）。官服不一定回推给小号观战连接，因此需要受控本地回显到大号游戏画面和网页记录，并用 `_last_self_chat` 去重，防止官服回推时重复显示。
- `session.py::send_room_chat` 增加 `local_echo=False` 供中继代发使用，避免未收到官服回送时先显示假成功。

### 21.6 客户端模式与 FRP

- 工作台「第三方启动」按所选模式启动网页大厅：
  1. 小号自动跟随模式（聊天显示到大号游戏画面）：不拉 FRP。
  2. 房主中继服务端模式（小号池自动跟房 + HTTP/SSE 端口 + FRP）：`frpc-webproxy.toml` 本机 `127.0.0.1:8765` → 内网 `25575` → 公网 `zjc.rainplay.cn:25578`。
  3. 车队队友接收端模式：直接连 FRP 地址接收房间消息，并将远端消息注入本机大号游戏画面。
- 4399 图形验证码：检测 `need_captcha` 时展示验证码图片让用户输入，不再只提示打开官方登录器；网页大厅提供 `/api/login/captcha` 拉取验证码，登录表单支持 `captcha_code/captcha_session`。
- 实测记录：82 频道 52 房纯协议无头进局收到 `111`；完整打一局无异常。房间成员/聊天显示的偶发 `Robot9527`、击杀图标偶发消失属于客户端资源/实体同步表现，未证实与协议中继有关。

*§21 记录：2026-12-25*

### 21.7 等待房小号发消息权限修复（2026-12-26）

- 现象：小号只在房间内、尚未通过 `startGame` 绑定对局时，能收到战斗聊天，但中继网页发出的消息进不去。
- 根因：`send_to_room` 在等待房阶段仍用 `createBattleMessage` 发 `battle_all`；官服对未绑定对局的观战位不接受该 RPC，消息被静默丢弃。等待区频道 `current` 走 `createMessage`（`ServersLogic.as`：`createMessage` / `createBattleMessage`），房间成员具备发言权限。
- 修复：
  - `session.py` 新增 `in_game_server` 字段，由 `callBackRefreshUserStatus` / `callBackRefreshReadyUsersStatusStartGame` / `callBackRefreshUserEndGame` 维护；`/api/observer/status` 暴露该字段。
  - `room_chat_relay.py` 的 `send_to_room` 仅在 `in_battle and in_game_server` 时用 `battle_all`；等待房阶段把 `battle_all` 自动降级到 `current`（`createMessage`），网页默认「自动（推荐）」。
  - `observer_follower.py::_enter_room_as_observer` 在大号已在战斗时等待最多 2 秒刷新 `in_game_server`，避免进房瞬间误判为等待房。
- 回归：`test_waiting_room_send_uses_create_message_not_battle_rpc` 验证等待房发出 `createMessage` + `current`；全量 239 项通过。

### 21.8 个人仓库装备接口改进（2026-12-26）

- 官方 `ServersLogic.equip(param1:int, param2:String)` → `callRemote("equip", [bagIndex, storageId])`；回包 `onEquip(bagIndex, storageId, code)`：`code=1` 成功，`-1/-2/-3` 分别对应不可装备/槽位或已装备/过期或无权限。
- `session.py::equip_item` 等待窗口由 40 提到 60，解析 `code` 并返回中文错误；`ui_server.py` 的 `/api/bag/equip` 失败时返回 HTTP 400 + `error`，前端 `api()` 会直接 toast 出原因，不再静默失败或误报成功。
- `unequip_item` 同步提高到 60。

### 21.9 自动重连安全窗口复核（2026-12-26）

- `seamless_proxy.py::_trigger_proactive_round_start_reconnect` 保持「爆破每回合 `StartNewSection` 后 1.0 秒主动重连」策略，冷却 5 秒，可用 `SSJJ_BOMB_ROUND_RECONNECT=0` 关闭。
- 注释与 §18.12 一致：在结算冻结期/回合中途重连会被服务端按「已开局中途进场」判为死亡观战；`StartNewSection + 1s` 时角色已在出生点存活就位，重连保留存活实体并把约 150s 计时器清零。
- 用户反馈完整打一局无异常，但「存活状态下主动重连是否改变生死状态」仍需下一局带日志定点验证；不要把静态代码注释当成独立实测结论。

*§21.7–21.9 记录：2026-12-26*
