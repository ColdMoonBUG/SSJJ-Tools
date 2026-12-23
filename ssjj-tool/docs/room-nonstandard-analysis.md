# 「沙漠狂潮 + 20 回合」这类非常规房间到底怎么回事 —— 实测 + 配置级复盘

> 结论先行（已用你账号在联通二区实测，并对照官方 gamedata 配置）：
> 1. **服务端其实校验得很严**，`createRoom` 会按 名字/密码/人数/模式-频道/模式/地图/规则/规则内容 逐项校验，分别返回错误码 2001~2009。第一版「服务端不校验」的说法是错的，以此文档为准。
> 2. **沙漠狂潮 = 场景测试(raceType=2000) 专用地图**（mapConfig 里它的 `<type>` 只有 `2000`）。
> 3. **场景测试(2000) 只在一个 `channelType=999「内网测试频道(ceshi)」` 里开放**；这个频道在正式服并不下发（实测 `channelAvaliable(999)` 服务器无任何回包）。所以在联通二区，**谁都建不出沙漠狂潮房**——不是「正常人」建不出，是正式服根本没开这个入口。
> 4. 第三方工具 / 改过的客户端之所以能在下拉里"选到"沙漠狂潮和 20 回合，是因为它们**直接读完整 `mapConfig`（269 张图）和任意 `ruleValue` 整数，跳过了官方 UI 的三层过滤**；真正发出 `createRoom` 时，正式服照样按配置拒绝（实测返回 2007/2005/2004/2008）。
> 5. 想让这种房真的成立，只能在**私服 / 内网测试服**里把「内网测试频道(999) + 场景测试(2000)」开出来。

---

## 1. 实测记录（联通二区 · 账号 29917423）

| # | raceType | sceneId | ruleType | ruleValue | 频道 | 结果 | 服务端返回码含义 |
|---|---|---|---|---|---|---|---|
| A | 2 爆破 | 1 沙漠Ⅱ | 3 | 9 | 1099 综合 | ✅ 成功，roomId=302205682824599 | 正常建房 |
| B | 2 爆破 | 1 沙漠Ⅱ | 3 | **20** | 1099 | ❌ `callBackCanNotCreateRoom` status=-8 | 2008 游戏规则非法（20 不在爆破回合白名单） |
| C | 2/3 | **88 沙漠狂潮** | — | — | 1099/119 | ❌ status=-7 | 2007 游戏地图非法（88 不属于该模式） |
| D | **2000 场景测试** | 88 | 3 | 7/20 | 1099 / 491 | ❌ status=-5 | 2005 游戏类型与频道类型不符（该频道不开放场景测试） |
| E | 2000 | 88 | 3 | 7/20 | 66 经典 | ❌ status=-4 | 2004 人数非法（该频道人数白名单不含此模式） |
| F | — | — | — | — | **999 内网测试** | `channelAvaliable(999)` 超时无回包 | 正式服不存在该频道 |

> A 成功说明协议客户端完全正常、能真建房；B/C/D/E 说明「20 回合」「沙漠狂潮」「场景测试」都是被服务端按配置挡掉的，不是客户端显示问题。F 坐实了「内网测试频道」在正式服不存在。

---

## 2. 服务端到底按什么校验（错误码来自 i18n）

`LobbyLogic.callbackCanNotCreateRoom(param1)` → `LanguageConfig.getErrorCode(2000, Math.abs(param1))`，即取 `ERRORCODE_{2000+|code|}`。
官方 `i18n.txt`（`D:\code\sjsf\_work\legacy\clean_lobby\i18n.txt:2006-2014`）：

```
ERRORCODE_2001=房间名为空
ERRORCODE_2002=房间名超过12个字
ERRORCODE_2003=房间密码超过50个字
ERRORCODE_2004=房间最大人数非法
ERRORCODE_2005=房间游戏类型与频道类型不符
ERRORCODE_2006=房间游戏类型非法
ERRORCODE_2007=房间游戏地图非法
ERRORCODE_2008=房间游戏规则非法
ERRORCODE_2009=房间游戏规则内容非法
```

也就是说，`createRoom` 的 `bean.RoomInfo` 每个字段服务端都要对配置表：

- **模式 vs 频道**：`channelRule.json`（按 `allowedRoomTypeId` 存 `mode` 白名单）。
- **地图**：`mapConfig`（`map_*.xml`）每张图 `<type>/<subType>` 声明归属模式；`2007` 就是 map 的 type 不含所报模式。
- **人数**：`channel_roomMember.json`（按 mode + channelType 给 `member` 白名单 + `base`）。
- **规则类型/数值**：`channel_roomRule.json`（按 mode + channelType 给 `ruleType` 和 `rules` 数值白名单）；`2008/2009` 对应规则类型/规则数值不在表内。

### 关键配置实证

- 沙漠狂潮（`map_*.xml` 的 `<child><id>88`）：
  ```xml
  <id>88</id><name>沙漠狂潮</name>
  <type>2000</type>            <!-- 只属于 2000 场景测试 -->
  <subType/><defaultPlayerNum>12</defaultPlayerNum>
  ```
- 场景测试（`gamemode_*.xml`）：
  ```xml
  <mode id="2000" name="场景测试" parentId="1"><rule id="3" target="7"/>...</mode>
  ```
- 场景测试只在哪个频道：`channelRule.json` 里只有 **id=999** 的 `mode` 列表含 `2000`，且
  `channelType="ceshi" channelTypeName="内网测试频道"`。
- 场景测试的人数：`channel_roomMember.json` id=506，`type="2000"`，`member="12|16" base=16`，但 `channelType` **不含 220/221…等正式频道类型**，只含 `…|999`。
- 场景测试的规则：`channel_roomRule.json` **没有 type=2000 的条目** → 正式流程里它没有对外公布的可选回合值，默认走 gamemode 的 `rule 3 target 7`。

结论：**沙漠狂潮这张图从配置上就被绑死在「场景测试(2000) @ 内网测试频道(999)」这一条内网链路里**，正式服既不下发 999 频道，`channel_roomRule` 也没给它开放回合值，所以正式服无解。

---

## 3. 那第三方工具/改过的客户端为什么能"选"到它

官方大厅的创建界面做了三层过滤（所以"正常人"看不到）：

1. **模式列表**：`CreateRoomMediator.initView` 用 `Common.modeHideFilter(...)` 把内部测试模式过滤掉。
2. **地图下拉**：`onModeChange` → `mapProxy.getCurChannelMapDP(mode)`，只列该模式 type 命中的地图（`MapProxy.as:64-126` 读所有 269 张图后用 type 归类，UI 再按模式取子集）。
3. **回合下拉**：`onRefreshRules` → `gameConfigProxy.getRuleValueDp(mode, ruleType)`，只填服务端 `rules` 白名单（`GameConfigProxy.as:320-335`）。

而"工具"直接把这些过滤去掉：把 `mapConfig` 全 269 张图（含 `88 沙漠狂潮`）塞进下拉、把 `ruleValue` 当自由整数填 20。UI 上看着"能选"，但点创建时，`createRoom` 发到官服还是被上面第 2 节那套校验挡住。**"能选" ≠ "能建"。**

另外官方客户端本身还留了个内测后门：`CreateRoomMediator.createRoom()` 里

```as3
if(_loc4_.raceType == 999){                      // 隐藏的“测试模式”
   _loc4_.raceType = int(view.testModelInput.text);   // 任意模式号
   _loc4_.sceneId  = int(view.testMapInput.text);     // 任意地图号
}
```

`testModelInput/testMapInput` 仅在 `param1==999` 时可见（`:550`）。这就是"填任意 raceType/sceneId"的内测入口——但它同样要过服务端那道校验，正式服填 88 一样会被 `2007` 打回。

---

## 4. 想真的建出「沙漠狂潮 / 非常规房」要满足什么

只有在**私服 / 内网测试服**里，把下面这条链路打开，才可能成功（正式服没有）：

- 目标频道类型 `channelType=999`（内网测试频道）存在且可进；
- `channelRule[999].mode` 含 `2000`（已含）；
- `channel_roomMember` 的 `type=2000` 条目 `channelType` 含 `999`（已含，member=12|16）；
- `channel_roomRule` 给 `type=2000` 配一条 `ruleType=3` 且 `rules` 里放上你想要的回合值（比如 7、20……，**这一条要私服自己加**，官方表里没有）。

满足后，用 `create_room(race_type=2000, scene_id=88, rule_type=3, rule_value=<白名单内>, game_limit=12|16, channel_id=<999频道>)` 即可。参数解析/发送部分本仓库已具备（见 `scripts/create_custom_room.py`）；缺的只是服务器把 999/2000 这条链路开出来。

---

## 5. 复现命令（本仓库）

- 控制实验（能成功的普通房，证明链路正常）：
  ```powershell
  python scripts\create_custom_room.py --sid 5 --user <账号> --pass <密码> --server 联通二区 ^
    --race-type 2 --rule-type 3 --rule-value 9 --scene-id 1 --limit 16 --channel 1099 --hold 15
  ```
- 尝试非常规（正式服会被拒，用来观察错误码）：
  ```powershell
  # 20 回合（预期 2008 规则非法）
  python scripts\create_custom_room.py ... --race-type 2 --rule-type 3 --rule-value 20 --scene-id 1 ...
  # 沙漠狂潮（预期 2007 地图非法）
  python scripts\create_custom_room.py ... --race-type 2 --rule-type 3 --rule-value 9 --scene-id 88 ...
  # 场景测试模式（预期 2005 类型与频道不符）
  python scripts\create_custom_room.py ... --race-type 2000 --rule-type 3 --rule-value 7 --scene-id 88 ...
  ```
- 配置求解器（离线算出每个频道类型"合法可建"的组合）：
  ```powershell
  python scripts\solve_room.py
  ```

---

## 6. 一句话总结

**「沙漠狂潮 + 20 回合」不是靠内存/封包绕过了什么，而是官方配置里「场景测试(2000) × 内网测试频道(999)」这条内部链路的产物；正式服根本没下发该频道，`channelAvaliable(999)` 实测无回包，所以正式服无法创建。** 第三方工具能"选到"只是因为它们无视了 UI 的「模式/地图/回合」三层过滤，直接读全量配置；真正的 `createRoom` 到服务端仍会被 2004/2005/2007/2008/2009 按配置逐项拒绝。要复刻这种房，得在私服/内网测试服把 999 频道与 2000 模式（含自定义回合值）开出来。
