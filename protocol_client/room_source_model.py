"""Official room parameter source model and read-only reachability probes.

Models every source that can influence a room's final (raceType, sceneId,
ruleType, ruleValue, limitNumber) across lobby tables, client UI/cache,
server runtime/privileges, zone environment, and battle layer (method 12).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .room_rules import OfficialRoomRules


@dataclass(frozen=True)
class ParameterSource:
    source_id: str
    name: str
    layer: str  # lobby_table | client_ui_cache | lobby_server_privilege | zone_env | battle_layer
    affects: tuple[str, ...]
    reachability: str  # reachable | conditional | unreachable
    activation_condition: str
    evidence: str


@dataclass(frozen=True)
class MechanismHypothesis:
    rank: int
    code: str
    title: str
    layer: str
    likelihood: str  # high | medium | low | ruled_out
    minimal_experiment: str
    verdict: str
    evidence: str


def build_source_model(rules: OfficialRoomRules) -> list[ParameterSource]:
    """Build the complete room-parameter source model grounded in official gamedata."""
    ct1_modes = len(rules.allowed_modes_for_channel(1))
    mode2_maps = len(rules.allowed_maps(2, channel_type=1))
    mode2_rules = sorted(rules.allowed_rules(2, channel_type=1).get(3, set()))
    all_rt2 = sorted({v for by_ch in rules._mode_channel_rules.values() for by_rt in by_ch.values() for v in by_rt.get(2, set())})
    all_rt3 = sorted({v for by_ch in rules._mode_channel_rules.values() for by_rt in by_ch.values() for v in by_rt.get(3, set())})

    return [
        ParameterSource(
            source_id="channel_rule",
            name="gamedata/channelRule.json",
            layer="lobby_table",
            affects=("raceType", "subRaceType"),
            reachability="reachable",
            activation_condition="进入对应 channelType 的大厅频道后生效（如 ct=1 普通/综合频道）",
            evidence=f"ct=1 允许 {ct1_modes} 个模式；ct=999(内网测试) 含 mode=2000(场景测试)；越界返 2005",
        ),
        ParameterSource(
            source_id="channel_map_sort",
            name="gamedata/channel_map_sort.json",
            layer="lobby_table",
            affects=("sceneId",),
            reachability="reachable",
            activation_condition="权威模式×频道地图白名单，createRoom/updateRoom 均强校验",
            evidence=f"mode=2 在 ct=1 下含 {mode2_maps} 张图（含交叉图 921/919/914/40/18/1，不含 910/31/42/88）；越界返 2007",
        ),
        ParameterSource(
            source_id="channel_room_member",
            name="gamedata/channel_roomMember.json",
            layer="lobby_table",
            affects=("limitNumber",),
            reachability="reachable",
            activation_condition="按模式×频道限制房间人数上限",
            evidence="mode=2 在 ct=1 允许 [2,4,8,10,12,16]；越界返 2004",
        ),
        ParameterSource(
            source_id="channel_room_rule",
            name="gamedata/channel_roomRule.json",
            layer="lobby_table",
            affects=("ruleType", "ruleValue"),
            reachability="reachable",
            activation_condition="按模式×频道限制胜利规则类型与可选数值（含约战回合组）",
            evidence=f"mode=2 在 ct=1 允许 ruleType=3 取值 {mode2_rules}（14 回合官服实测可用）；全服 ruleType=2 仅 {all_rt2} 分钟、ruleType=3 仅 {all_rt3} 回合",
        ),
        ParameterSource(
            source_id="legacy_xml_and_client_tables",
            name="map_*.xml / roomRule_client.json / roomRace.json / hallModeRule.json",
            layer="lobby_table",
            affects=("display_only",),
            reachability="unreachable",
            activation_condition="仅用于客户端展示名称/入口分类，不作为官服建房校验白名单",
            evidence="map_*.xml 与 channel_map_sort 对称差 1013 条；仅在 xml 中的组合无法通过官服校验",
        ),
        ParameterSource(
            source_id="race_map_matchmaking",
            name="gamedata/race_map.json + createRaceRoom",
            layer="lobby_table",
            affects=("raceType", "sceneId", "ruleType", "ruleValue"),
            reachability="unreachable",
            activation_condition="仅服务端排位匹配队列自动分配（团队 6 分钟 / 爆破 8 回合），createRaceRoom 无入参",
            evidence="实测 callbackCreateRaceRoom 仅返回 4 字段 ClientRaceRoom(id/creatorId/capacity/status)，不进大厅房间列表",
        ),
        ParameterSource(
            source_id="weapon_customize",
            name="gamedata/weapon_customize.json (customizeWeaponIndexList)",
            layer="lobby_table",
            affects=("weaponBan", "customizeWeaponRoundNum"),
            reachability="conditional",
            activation_condition="需同时满足 channelType=214 + mode∈{2,23,6,14,33,31,119} + vipLv≥10 + 道具1087(武器自定义卡)",
            evidence="不满足条件官服返 -14；roundNum=10 是剩余可用场次而非单局回合，单局规则仍受 channel_roomRule 约束",
        ),
        ParameterSource(
            source_id="client_ui_cache_and_fastjoin",
            name="CreateRoomMediator(999) / fastSettingBean / fastJoinRoom / updateRoom",
            layer="client_ui_cache",
            affects=("raceType", "sceneId", "ruleType", "ruleValue"),
            reachability="reachable",
            activation_condition="合法参数内可创建、快速匹配已有房或同房更新规则；不提供越界通道",
            evidence="mode=999 为纯前端输入框；fastJoinRoom 无匹配不代建；updateRoom 非法改图/改模式被服务端静默忽略",
        ),
        ParameterSource(
            source_id="gm_server_privilege",
            name="服务端 GM / 运营特权模板 (RoomInfo.isGmCreated)",
            layer="lobby_server_privilege",
            affects=("raceType", "sceneId", "ruleType", "ruleValue", "limitNumber"),
            reachability="unreachable",
            activation_condition="仅服务端按白名单/GM 账号权限或运营后台直建生效，普通客户端提交 isGmCreated=true 被忽略",
            evidence="官服实测普通账号传 isGmCreated=true 无效；是官服出现超规参数(如 20 回合/2 小时)的主要服务端机制",
        ),
        ParameterSource(
            source_id="zone_and_test_channels",
            name="内网测试频道(ct=999) / 预发布测试区服(41/38/35/1) / 跨服大厅(GRoom)",
            layer="zone_env",
            affects=("raceType", "sceneId", "ruleType", "ruleValue"),
            reachability="unreachable",
            activation_condition="依赖服务端区服白名单与频道开放配置",
            evidence="联通二区未下发 ct=999/214 且跨服代理端口未开放；测试服 41/38/35 无权限、1 超时",
        ),
        ParameterSource(
            source_id="battle_layer_roomdata",
            name="战斗服 method 12 (RoomData: RaceType / WinScore / SectionTime)",
            layer="battle_layer",
            affects=("RaceType", "WinScore", "SectionTime", "WeaponPool"),
            reachability="unreachable",
            activation_condition="官服由大厅开局分配并由战斗服 S->C 权威下发；本地 Loopback/自建战斗服可独立配置",
            evidence="CallBackRoomDataHandler.cs 按 method 12 #1 RaceType 切换 GameRuleFactory，普通客户端无法篡改官服 S->C 下发",
        ),
    ]


HYPOTHESES_CATALOG: tuple[MechanismHypothesis, ...] = (
    MechanismHypothesis(
        rank=1,
        code="H1",
        title="自建大厅 / 本地模拟服务端放宽规则与地图校验",
        layer="zone_env",
        likelihood="high",
        minimal_experiment="本地 SelfBuiltLobby 开启 custom_rule_overrides={2:{3:{20}}} / extra_allowed_scenes={2:{910}}，发标准 createRoom",
        verdict="已本地复现（仅自建/本地测试环境，非官服）",
        evidence="run_goal.py + test_self_built_lobby_local_configurable_switches 全绿通过",
    ),
    MechanismHypothesis(
        rank=2,
        code="H2",
        title="官方 GM / 运营后台特权模板直建（isGmCreated=true）",
        layer="lobby_server_privilege",
        likelihood="high",
        minimal_experiment="检查 RoomInfo.isGmCreated 与普通账号提交 isGmCreated=true 的官服回包",
        verdict="普通客户端不可达（服务端按账号权限判定，忽略客户端标记）",
        evidence="AS3 存在 isGmCreated 展示分支；普通账号提交被忽略，标准表无 20 回合/120 分钟",
    ),
    MechanismHypothesis(
        rank=3,
        code="H3",
        title="内网测试频道（channelType=999, ceshi）或测试区服专属规则",
        layer="zone_env",
        likelihood="high",
        minimal_experiment="核对 channelRule[999] 与联通二区 get_channels() 列表及测试服 41/38/35/1 连通性",
        verdict="普通客户端不可达（正式服未下发 ct=999，测试服无权限/超时）",
        evidence="channelRule[999] 含 mode=2000(场景测试)，联通二区 25 个频道中无 ct=999",
    ),
    MechanismHypothesis(
        rank=4,
        code="H4",
        title="战斗服层 method 12 (RoomData) 独立下发 / 本地 Loopback 注入",
        layer="battle_layer",
        likelihood="medium",
        minimal_experiment="检查 CallBackRoomDataHandler.cs 与进图初始化协议抓包",
        verdict="官服不可达（S->C 权威下发）；本地自建战斗服可达",
        evidence="method 12 #1 直接驱动 GameRuleFactory，与大厅房间列表解耦",
    ),
    MechanismHypothesis(
        rank=5,
        code="H5",
        title="历史版本 / 限时活动频道曾短暂开放高回合或长时规则",
        layer="lobby_table",
        likelihood="medium",
        minimal_experiment="拉取并解包线上 CDN 最新 GameData_f0918a37034d119ab8547093a2ebe029.bin 全量核对",
        verdict="当前线上版本已无此类条目（4 张核心表与本地快照 100% 一致）",
        evidence="当前 CDN channel_roomRule 209 条中 ruleType=3 最高 15、ruleType=2 最高 12 分钟",
    ),
    MechanismHypothesis(
        rank=6,
        code="H6",
        title="旧 map_*.xml 与权威 channel_map_sort.json 差异导致的“伪跨模式”认知",
        layer="lobby_table",
        likelihood="high",
        minimal_experiment="对比 channel_map_sort.json 与 map_*.xml 对 914/921 的模式集合",
        verdict="已证实为线上“跨模式房”误判主因（914/921 本就是原生交叉白名单图）",
        evidence="两表对称差 1013 条；921 在 channel_map_sort 同时属于模式 2/3/14/44/119/134/147/170",
    ),
    MechanismHypothesis(
        rank=7,
        code="H7",
        title="未暴露给普通 UI 下拉的合法规则组（如约战回合组 10/14）",
        layer="lobby_table",
        likelihood="high",
        minimal_experiment="在联通二区 ch=74(ct=1) 用 race=2, scene=921, ruleType=3, ruleValue=14 受控建房",
        verdict="14 回合已实测可达，但该组上限即为 14，仍不含 20",
        evidence="官服实测 ch=74 roomId=20455828207604 rule=3/14 建房成功；ruleValue=20 返 -8",
    ),
    MechanismHypothesis(
        rank=8,
        code="H8",
        title="语义混淆：杀敌数 20人 / 武器卡 10场 / 经验上限 7200000ms(2小时)",
        layer="client_ui_cache",
        likelihood="medium",
        minimal_experiment="全局检索 channel_roomRule 中 20、AS3 中 7200000 及 customizeWeaponRoundNum",
        verdict="已证实三者均非单局回合/时长",
        evidence="20 仅见于 ruleType=1(杀敌数)；roundNum=10 为可用场次；7200000ms 为 ExpSource 经验时长阈值",
    ),
    MechanismHypothesis(
        rank=9,
        code="H9",
        title="跨服大厅（GRoom / GlobalRoomInfo）使用独立规则表",
        layer="zone_env",
        likelihood="low",
        minimal_experiment="检查 GRoomLogic.as/GRoomProtocol.as 与联通二区跨服代理端口",
        verdict="本服不可达（跨服大厅未开放，端口连接被拒；且复用同套 2000+abs(code) 校验）",
        evidence="实测跨服频道列表无返回、代理端口拒连",
    ),
    MechanismHypothesis(
        rank=10,
        code="H10",
        title="updateRoom 局部字段省略或先建原生房再切模式绕过",
        layer="client_ui_cache",
        likelihood="ruled_out",
        minimal_experiment="先建 132×910 再发 updateRoom(改模式=2/省 sceneId/置 0)，核对 roomList",
        verdict="已证伪（服务端完整重校验，非法请求静默忽略）",
        evidence="官服与本地严格 SelfBuiltLobby 均保持原 132×910 不变",
    ),
    MechanismHypothesis(
        rank=11,
        code="H11",
        title="非标准入口（createRaceRoom / fastJoinRoom）跳过标准校验代建",
        layer="client_ui_cache",
        likelihood="ruled_out",
        minimal_experiment="官服实测 createRaceRoom([]) 与 fastJoinRoom 无匹配分支",
        verdict="已证伪（createRaceRoom 仅建 4 字段排位容器；fastJoinRoom 无匹配不代建）",
        evidence="实测 callbackCreateRaceRoom 不进大厅列表；fastJoinRoom 无匹配仅回 callBackFastJoinRoomIsFail",
    ),
    MechanismHypothesis(
        rank=12,
        code="H12",
        title="自定义武器房（weapon_customize）或特殊模式（999/2000/subRaceType）注入",
        layer="lobby_table",
        likelihood="ruled_out",
        minimal_experiment="核对 weapon_customize.json、CreateRoomMediator(999) 及官服回包",
        verdict="已证伪（武器房需 ch=214+vip10+1087 且不改单局规则；999/subRaceType 分别返 -4/-6）",
        evidence="官服实测 -14 / -4 / -6，AS3 源码证实 999 仅为前端测试输入框",
    ),
)


def probe_target_reachability(
    rules: OfficialRoomRules,
    *,
    race_type: int,
    scene_id: int,
    rule_type: int,
    rule_value: int,
    limit_number: int,
    sub_race_type: int = 0,
    channel_type: int = 1,
) -> dict[str, Any]:
    """Read-only probe explaining whether a target room tuple is reachable by a normal client."""
    audit = rules.validate_room_entry(
        {
            "roomId": 0,
            "channelId": 0,
            "roomName": "探测样本",
            "raceType": race_type,
            "subRaceType": sub_race_type,
            "sceneId": scene_id,
            "ruleType": rule_type,
            "ruleValue": rule_value,
            "limitNumber": limit_number,
        },
        channel_type=channel_type,
        check_name=True,
    )
    eff = sub_race_type if sub_race_type > 0 else race_type
    allowed_maps = sorted(rules.allowed_maps(eff, channel_type))
    allowed_rules = rules.allowed_rules(eff, channel_type)
    allowed_rt_vals = sorted(allowed_rules.get(rule_type, set()))
    allowed_members = sorted(rules.allowed_members(eff, channel_type))

    suggestion: dict[str, Any] = {
        "raceType": race_type,
        "subRaceType": sub_race_type,
        "sceneId": scene_id if scene_id in allowed_maps else (allowed_maps[0] if allowed_maps else None),
        "ruleType": rule_type if rule_type in allowed_rules else (next(iter(allowed_rules)) if allowed_rules else None),
        "ruleValue": (
            rule_value
            if rule_value in allowed_rt_vals
            else (max(allowed_rt_vals) if allowed_rt_vals else None)
        ),
        "limitNumber": (
            limit_number
            if limit_number in allowed_members
            else (max(allowed_members) if allowed_members else None)
        ),
        "channelType": channel_type,
    }
    return {
        "reachable": audit.ok,
        "error_codes": list(audit.error_codes),
        "issues": list(audit.issues),
        "allowed_rule_values_for_type": allowed_rt_vals,
        "map_in_whitelist": scene_id in allowed_maps,
        "closest_legal_suggestion": suggestion,
    }
