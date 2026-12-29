"""Build the two offline indexes accompanying SSJJ_PROTOCOL_FLOW.md."""

import argparse
import ast
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree


DOCS = Path(__file__).resolve().parent
ROOT = DOCS.parent
OFFICIAL = Path(r"D:\code\sjsf\_work\reverse\official")
AS_DIRS = (
    "_analysis/preloader_src/scripts/login",
    "_analysis/preloader_src/scripts/lobbyNet",
    "_analysis/lobby_src/scripts/lobbyNet",
    "_analysis/lobby_src/scripts/acg/lobbyNet",
    "_analysis/lobby_src/scripts/globalRoom/net",
    "_analysis/lobby_src/scripts/lobby/model/rpg/net",
    "_analysis/lobby_src/scripts/lobby/model/chat/logic",
    "_analysis/lobby_src/scripts/lobby/model/chat/protocol",
)
RPC = re.compile(
    r'\b(callRemote|registerRPC)\s*\(\s*"([A-Za-z_$][\w$]*)"\s*(?=[,)])'
)
HANDLER = re.compile(r"\bAdd(Tcp|Udp)Handler\(new\s+(\w+)")
CONSTANT = re.compile(r"\bpublic const int (\w+)\s*=\s*(-?\d+)\s*;")
FUNCTION = re.compile(r"\bfunction\s+(\w+)\s*\(")
UI_CALL = re.compile(r"\b(ServersLogic|LobbyLogic)\.getInstance\(\)\.(\w+)\s*\(")

# The general-purpose main server also contains many features unrelated to a
# game session. Index session actions, ordinary UI queries and display events.
MAIN = set("""
getUserCharacterState callbackGetUserCharacterState loginV3 callBackLoginV3
createCharacter callBackCreateCharacter getUserDataByLogin callBackGetUserDataByLogin
getHallConfig onGetHallConfig getRoomChannel callChannelList channelAvaliable onChannelAvaliable
searchRoomListAllChannel onSearchRoomListAllChannel loginBattle callbackLoginBattle
getGlobalRoomChannel callbackGetGlobalRoomChannel globalRoomChannelAvaliable onGlobalRoomChannelAvaliable
matchGlobalRoom unMatchGlobalRoom onMatchGlobalRoom createRaceRoom callbackCreateRaceRoom
joinRaceRoom callbackJoinRaceRoom leaveRaceRoom callbackLeaveRaceRoom batchInviteJoinRaceRoom
onBatchInviteJoinRaceRoom onInviteJoinRaceRoom callbackRaceUserLeave callbackRaceUserJoin
callbackRefreshRaceUserStatus callbackRefreshRaceRoomMatchStatus onUpdateRaceRoomUserNum
enterRace callbackEnterRace startRaceMatch readyRaceMatch startRaceGame onStartRaceGameFail
callBackBattleEnd onChangeRankScoreAfterRaceBattle selectBag onSelectBag equip onEquip
unequip onUnequip avatarChanged callBackAvatarChanged selectAvatarBag callBackSelectAvatarBag
equipRootAvatar callBackEquipRootAvatar onPushMessageByBugleType callbackSyncUnreadWindows
onChangeRpgBeanPropertyValue onInviteJoinRoom refreshRoomStatus onRefreshRoomStatus
lookupFriendshipRooms callbackLookupFriendshipRooms callbackInvitedJoinChannelTeam
callbackInvitedJoinChallengeTeam updateMatchNum getGameChannelServerInfo callbackGetGameChannelServerInfo
getChannelServerInfoByType callbackGetChannelServerInfo getHallServerConfig onGetServerHallConfig
showHallAnnounce callBackShowHallAnnounce login loginQQ
showCharacterBattleReport callBackShowCharacterBattleReport showSingleBattleReport
callBackShowSingleBattleReport getHistoryKingScuffleBattleReport callbackGetHistoryKingScuffleBattleReport
onCheckIllegalPlayerOrTeamName
""".split())
UI_DOMAIN = re.compile(
    r"friend|mail|shop|storage|rank|task|achv|achievement|activity|skin|teamlist|"
    r"avatar|bag|equip|dress|rpg|weapon|pet|clan|guild|notice|season|medal", re.I
)
UI_QUERY = re.compile(r"^(?:on|callback)?(?:get|query|show)", re.I)
UI_EVENT = re.compile(r"^(?:on|callback)", re.I)
NON_GAME_EVENT = re.compile(
    r"^Ace|Gameguard|CheckGamePlus|Plugin|Debug|AntiCheat|BiozSessionReport|"
    r"Password|Token|Signature|Captcha|AntiHack|Cheat|^GM|^callbackGM|^onGM", re.I
)
MENU_SEND = set("""
Login LoadingSuccess BackLobby AnotherGame SelectPlayerId SelectItemIndex BuyItem ItemSelectEvent
SelectPlayerPersonalityData startVote vote SelectMode refreshBuffList adventureBuyItem
adventureShopQuery buyRougeItem selectLvProp refreshRougeShop closeRougeShop selectRougeEndlessMode
""".split())
SESSION_METHODS = set("""
connect send_heartbeat refresh_user_data select_bag equip_item unequip_item change_role_team
select_avatar_bag equip_avatar request_battle_token get_channels ensure_channel list_channel_rooms
search_rooms enter_room create_room leave_room change_team switch_to_observer start_game
_handle_channel_push
""".split())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ui_references():
    refs = {}
    base = ROOT / "_analysis/lobby_src/scripts/lobby"
    for directory in ("view", "controller"):
        surface = base / directory
        if not surface.is_dir():
            raise FileNotFoundError(surface)
        for path in sorted(surface.rglob("*.as")):
            file = path.relative_to(ROOT).as_posix()
            if re.search(r"/(?:admin|debug|gm|test)|cheat", file, re.I):
                continue
            code = path.read_text(encoding="utf-8-sig")
            for match in UI_CALL.finditer(code):
                if match.groups() not in refs and not NON_GAME_EVENT.search(match[2]):
                    refs[match.groups()] = {"file": file, "line": code.count("\n", 0, match.start()) + 1}
    return refs


def lobby_catalog():
    records = []
    all_names = set()
    ui = ui_references()
    main_ui_names = {n.lower() for owner, n in ui if owner == "ServersLogic"}
    for directory in AS_DIRS:
        files = sorted((ROOT / directory).rglob("*.as"))
        if not files:
            raise FileNotFoundError(directory)
        for path in files:
            sites = defaultdict(list)
            callbacks = defaultdict(set)
            callers = defaultdict(set)
            function = ""
            for line, code in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
                if code.lstrip().startswith(("//", "/*", "*")):
                    continue
                declaration = FUNCTION.search(code)
                if declaration:
                    function = declaration[1]
                for match in RPC.finditer(code):
                    op, name = match.groups()
                    direction = "C>S" if op == "callRemote" else "S>C"
                    sites[direction, name].append(line)
                    if direction == "C>S" and function:
                        callers[name].add(function)
                    if direction == "S>C":
                        handler = re.match(r",\s*[\w$]+\.(\w+)", code[match.end():])
                        if handler:
                            callbacks[direction, name].add(handler[1])
            if not sites:
                continue
            file = path.relative_to(ROOT).as_posix()
            records.append({
                "kind": "lobby_module", "file": file, "sha256": sha(path),
                "sendNames": sum(d == "C>S" for d, n in sites),
                "receiveNames": sum(d == "S>C" for d, n in sites),
                "literalSites": sum(map(len, sites.values())),
            })
            all_names.update(sites)
            for (direction, name), lines in sorted(sites.items()):
                examples = [dict(method=n, **ui[path.stem, n]) for n in sorted(callers[name])
                            if (path.stem, n) in ui]
                if path.stem in {"ServersLogic", "ServersProtocol"}:
                    query_or_event = UI_QUERY.match(name) or (direction == "S>C" and UI_EVENT.match(name))
                    matched_ui = (direction == "S>C"
                                  and UI_EVENT.sub("", name, count=1).lower() in main_ui_names)
                    ordinary = examples or matched_ui or (query_or_event and UI_DOMAIN.search(name))
                    if name not in MAIN and (not ordinary or NON_GAME_EVENT.search(name)):
                        continue
                row = {"kind": "lobby_rpc", "direction": direction, "name": name,
                       "file": file, "lines": lines}
                if callers[name]:
                    row["wrappers"] = sorted(callers[name])
                if examples:
                    row["uiExamples"] = examples
                if callbacks[direction, name]:
                    row["handlers"] = sorted(callbacks[direction, name])
                records.append(row)
    records.insert(0, {"kind": "lobby_scope", "roots": list(AS_DIRS),
                       "sendNames": sum(d == "C>S" for d, n in all_names),
                       "receiveNames": sum(d == "S>C" for d, n in all_names)})
    return records, all_names


def session_catalog(as_names):
    file = "ssjj-tool/protocol_client/session.py"
    tree = ast.parse((ROOT / file).read_text(encoding="utf-8-sig"))
    session = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "LobbySession")
    rows = []
    for method in session.body:
        if not isinstance(method, ast.FunctionDef) or method.name not in SESSION_METHODS:
            continue
        for node in ast.walk(method):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in {"_send", "_await"} and len(node.args) > 1):
                operation = node.func.id
                expr = node.args[1]
            elif (method.name == "_handle_channel_push" and isinstance(node, ast.Compare)
                  and isinstance(node.left, ast.Name) and node.left.id == "fn"
                  and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.In))):
                operation = "push"
                expr = node.comparators[0]
            else:
                continue
            values = expr.elts if isinstance(expr, (ast.Set, ast.List, ast.Tuple)) else [expr]
            direction = "C>S" if operation == "_send" else "S>C"
            for value in values:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    rows.append({"kind": "python_session", "file": file, "line": node.lineno,
                                 "method": method.name, "operation": operation, "direction": direction,
                                 "name": value.value, "as3LiteralInDirection": (direction, value.value) in as_names})
    return sorted(rows, key=lambda r: (r["line"], r["name"]))


def recorded_lobby_messages(inbound):
    # Archived frames only need the codec.
    from protocol_client.amf3 import decode_apc

    directory = ROOT / "ssjj-tool/protocol_client/captures"
    files = sorted({*directory.glob("lobby_reply_*.bin"), *directory.glob("lobby_rpc_*.bin"),
                    *directory.glob("user_bootstrap.bin")})
    rows = []
    for path in files:
        message = decode_apc(path.read_bytes())
        name = message["functionName"]
        args = message.get("parameters", [])
        row = {"kind": "archived_receive", "sample": path.name,
               "name": name if name in inbound else "(unmapped)", "arity": len(args)}
        if name == "callChannelList" and args and isinstance(args[0], list):
            types = Counter(x["allowedRoomTypeId"] for x in args[0])
            row["channelCount"] = len(args[0])
            row["channelTypeCounts"] = dict(sorted(types.items()))
        rows.append(row)
    return rows


def battle_catalog(official):
    src = official / "source"
    packet = src / "Assets.Sources.Networking.Packet"
    registry = src / "Assets.Sources.Systems.PacketHandle/PacketHandlerInitSystem.cs"
    records = []
    tcp_names = defaultdict(list)
    for name, direction, transport in [("ClientTcpMethod", "S>C", "TCP"),
                                       ("ServerTcpMethod", "C>S", "TCP"),
                                       ("ServerUdpMethod", "C>S", "UDP")]:
        path = packet / (name + ".cs")
        ids = []
        for line, code in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            match = CONSTANT.search(code)
            if not match:
                continue
            symbol, value = match[1], int(match[2])
            ids.append(value)
            if direction == "S>C":
                tcp_names[value].append(symbol)
            elif symbol in MENU_SEND:
                records.append({"kind": "battle_send", "transport": transport, "direction": direction,
                                "name": symbol, "id": value, "file": path.relative_to(official).as_posix(),
                                "line": line, "evidence": "constant"})
        records.append({"kind": "battle_constants", "transport": transport, "direction": direction,
                        "file": path.relative_to(official).as_posix(), "sha256": sha(path),
                        "declarations": len(ids), "distinctIds": len(set(ids))})

    totals = Counter()
    for line, code in enumerate(registry.read_text(encoding="utf-8-sig").splitlines(), 1):
        match = HANDLER.search(code)
        if not match:
            continue
        transport, handler = match[1].upper(), match[2]
        totals[transport] += 1
        if NON_GAME_EVENT.search(handler):
            continue
        path = src / "Assets.Sources.Systems.PacketHandle.Handlers" / (handler + ".cs")
        if not path.is_file():
            path = src / (handler + ".cs")
        code = path.read_text(encoding="utf-8-sig")
        method = re.search(r"\bint\s+MethodId\(\)\s*\{\s*return\s+(-?\d+)\s*;", code)
        value = int(method[1]) if method else None
        row = {"kind": "battle_receive", "transport": transport, "direction": "S>C",
               "id": value, "handler": handler, "file": path.relative_to(official).as_posix(),
               "registrationLine": line}
        if method:
            row["methodLine"] = code.count("\n", 0, method.start()) + 1
        if transport == "TCP":
            row["constantNamesAtId"] = tcp_names.get(value, [])
        records.append(row)
    records.append({"kind": "battle_registry", "file": registry.relative_to(official).as_posix(),
                    "sha256": sha(registry), "registrations": dict(totals)})
    return records


def ids(value):
    return [int(part) for part in str(value).split("|") if part.strip()]


def room_options(official):
    rows = []
    for name in ("channelRule", "channel_map_sort", "channel_roomMember", "channel_roomRule"):
        path = official / "gamedata" / (name + ".json")
        items = json.loads(path.read_bytes())
        rows.append({"kind": "input", "file": path.relative_to(official).as_posix(),
                     "sha256": sha(path), "entries": len(items)})
        for key, item in items.items():
            if name == "channelRule":
                rows.append({"kind": "channel", "key": key, "type": int(item["id"]),
                             "name": item["channelTypeName"], "modes": ids(item["mode"])})
                continue
            for index, data in enumerate(item["datas"]):
                row = {"key": key, "index": index, "modes": ids(item["type"]),
                       "channelTypes": ids(data["channelType"])}
                if name == "channel_map_sort":
                    row.update(kind="map_set", values=ids(data["map"]))
                elif name == "channel_roomMember":
                    row.update(kind="member_set", values=ids(data["member"]), default=int(data["base"]))
                else:
                    row.update(kind="rule_set", dataType=int(data["dataType"]),
                               ruleType=int(data["ruleType"]),
                               values=[int(opt["number"]) for opt in data["rules"].values()])
                rows.append(row)

    for kind, pattern, tag in [("mode", "gamemode_*.xml", "mode"), ("map", "map_*.xml", "child")]:
        files = sorted((official / "config").glob(pattern))
        if len(files) != 1:
            raise ValueError(f"Expected one {pattern} under {official / 'config'}, found {len(files)}")
        path = files[0]
        items = ElementTree.parse(path).getroot().findall(tag)
        rows.append({"kind": "input", "file": path.relative_to(official).as_posix(),
                     "sha256": sha(path), "entries": len(items)})
        for index, item in enumerate(items):
            if kind == "mode":
                rows.append({"kind": kind, "index": index, "id": int(item.attrib["id"]),
                             "name": item.attrib["name"], "parent": int(item.get("parentId", 0))})
            else:
                rows.append({"kind": kind, "index": index, "id": int(item.findtext("id")),
                             "name": item.findtext("name", "")})
    return rows


def check_room_options(rows, official):
    from protocol_client.room_rules import OfficialRoomRules

    reference = OfficialRoomRules.from_dirs(official / "gamedata", official / "config")
    maps = defaultdict(set)
    members = defaultdict(set)
    rules = defaultdict(lambda: defaultdict(set))
    modes = set()
    channels = set()
    for row in rows:
        if row["kind"] == "channel":
            channels.add(row["type"])
            if set(row["modes"]) != reference.allowed_modes_for_channel(row["type"]):
                raise ValueError(f"Channel mode list differs for {row['type']}")
        if row["kind"] not in {"map_set", "member_set", "rule_set"}:
            continue
        modes.update(row["modes"])
        channels.update(row["channelTypes"])
        for mode in row["modes"]:
            for channel in row["channelTypes"]:
                if row["kind"] == "map_set":
                    maps[mode, channel].update(row["values"])
                elif row["kind"] == "member_set":
                    members[mode, channel].update(row["values"])
                else:
                    rules[mode, channel][row["ruleType"]].update(row["values"])
    for mode in modes:
        for channel in channels:
            if (maps[mode, channel] != reference.allowed_maps(mode, channel)
                    or members[mode, channel] != reference.allowed_members(mode, channel)
                    or rules[mode, channel] != reference.allowed_rules(mode, channel)):
                raise ValueError(f"Room choices differ for mode {mode}, channel type {channel}")
    print(f"Room configuration matches for {len(modes)} modes x {len(channels)} channel types")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--official-root", type=Path, default=OFFICIAL)
    parser.add_argument("--check", action="store_true", help="compare with the saved indexes")
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / "ssjj-tool"))
    protocol, as_names = lobby_catalog()
    protocol.extend(session_catalog(as_names))
    protocol.extend(recorded_lobby_messages({n for d, n in as_names if d == "S>C"}))
    protocol.extend(battle_catalog(args.official_root))
    outputs = {"SSJJ_PROTOCOL_INDEX.jsonl": protocol,
               "SSJJ_ROOM_OPTIONS.jsonl": room_options(args.official_root)}
    if args.check:
        check_room_options(outputs["SSJJ_ROOM_OPTIONS.jsonl"], args.official_root)
    for name, rows in outputs.items():
        path = DOCS / name
        data = "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n"
                       for r in rows).encode("utf-8")
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8").encode("utf-8") != data:
                raise SystemExit(f"Index differs: {name}")
        else:
            with NamedTemporaryFile(dir=DOCS, delete=False) as tmp:
                tmp.write(data)
            Path(tmp.name).replace(path)
        print(name, dict(Counter(r["kind"] for r in rows)))


if __name__ == "__main__":
    main()
