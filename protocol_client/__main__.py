"""Run the minimal independent 4399 lobby room browser."""

from __future__ import annotations

import argparse
from getpass import getpass
from pathlib import Path
import time

from .session import LobbyError, LobbySession, fetch_lobby_page


def _clean(value: object) -> str:
    return "".join(char for char in str(value or "") if char.isprintable())[:48]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sid", type=int, default=5, help="4399 server ID; 5 = 联通二区")
    parser.add_argument("--race-type", type=int, default=2, help="room mode; 2 = classic")
    parser.add_argument("--sub-race-type", type=int, default=0)
    parser.add_argument("--map-id", type=int, default=0)
    parser.add_argument("--join-room", type=int, help="join this room ID after search")
    parser.add_argument("--join-first-open", action="store_true",
                        help="test by joining a waiting, unlocked room briefly")
    parser.add_argument("--hold-seconds", type=int, default=2)
    parser.add_argument("--reuse-capture", action="store_true",
                        help="reuse local ignored lobby_response.bin for protocol testing")
    parser.add_argument("--ui", action="store_true",
                        help="launch the 1:1 local lobby UI window instead of CLI mode")
    args = parser.parse_args()
    if args.ui:
        from .ui_server import run_ui_server
        return run_ui_server(sid_override=args.sid, replay_capture=args.reuse_capture)
    if args.reuse_capture:
        page = (Path(__file__).parent / "captures" / "lobby_response.bin").read_bytes()
    else:
        username = input("4399 account: ").strip()
        password = getpass("4399 password: ")
        try:
            page = fetch_lobby_page(username, password, args.sid)
        finally:
            password = ""
    with LobbySession(page) as lobby:
        print("Official lobby login: OK; server ID:", lobby.vars.get("serverId"))
        channels = lobby.get_channels()
        print("Channels available:", len(channels))
        rooms = lobby.search_rooms(args.race_type, args.sub_race_type, args.map_id)
        print("Rooms found:", len(rooms))
        for row in rooms[:30]:
            if not isinstance(row, dict):
                continue
            room_id = int(row.get("roomId") or 0)
            players = f"{row.get('accessNumber', 0)}/{row.get('limitNumber', 0)}"
            status = "waiting" if row.get("gameStatus") == 0 else "playing"
            print(f"  {room_id}  ch={room_id // (1 << 38)}  {players:>5}  "
                  f"{status:7}  map={row.get('sceneId')}  {_clean(row.get('roomName'))}")
        target = args.join_room
        if args.join_first_open:
            candidate = next((row for row in rooms if isinstance(row, dict)
                              and row.get("gameStatus") == 0
                              and not row.get("isEncrypt")
                              and row.get("isJoin")
                              and row.get("accessNumber", 0) < row.get("limitNumber", 0)), None)
            if not candidate:
                raise LobbyError("no waiting, unlocked room is currently joinable")
            target = int(candidate["roomId"])
        if target:
            if not any(isinstance(row, dict) and int(row.get("roomId") or 0) == target
                       for row in rooms):
                raise LobbyError("requested room is absent from the latest search")
            joined = lobby.enter_room(target)
            params = joined.get("parameters") or []
            print("Join reply:", joined.get("functionName"),
                  "status=", params[0] if params and isinstance(params[0], int) else "unknown")
            if args.hold_seconds > 0:
                time.sleep(min(args.hold_seconds, 30))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (LobbyError, OSError, ValueError) as exc:
        print("Client error:", exc)
        raise SystemExit(1)
