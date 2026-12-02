"""用官方微端（MicroClient）拉起战斗端。

原理：
  大厅页面里的 `startUnityClient(url)` → `wdapp.startUnityClient("wdapp"+token, 0, 0)`，
  其中 token 就是 `--la` 那个 base62 启动参数（我们 `encode_launch_arg` 算得出）。
  微端是官方签名的宿主，由它启动的战斗端，GameGuard/启动链全部正常。

用法：
    python -m protocol_client.lobby_launch --sid 5 --room <房间ID> --launch
    python -m protocol_client.lobby_launch --sid 5 --room <房间ID> --print-only
"""

from __future__ import annotations

import argparse
import sys
import time

from .battle_bridge import encode_launch_arg
from .session import LobbyError, LobbySession, fetch_lobby_page


def _profile() -> dict:
    try:
        from toolbox import quick_login  # type: ignore
        return quick_login.load_profile() or {}
    except Exception:
        return {}


def _wait_ticket(lobby: LobbySession, timeout: float = 8.0) -> dict | None:
    ticket = getattr(lobby, "pending_battle_ticket", None)
    if ticket:
        return ticket
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            lobby.poll_channel_events(timeout=0.15)
        except Exception:
            break
        ticket = getattr(lobby, "pending_battle_ticket", None)
        if ticket:
            return ticket
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="让官方微端拉起战斗端")
    parser.add_argument("--sid", type=int, default=5)
    parser.add_argument("--user", default="")
    parser.add_argument("--pass", dest="password", default="")
    parser.add_argument("--server", default="联通二区")
    parser.add_argument("--room", type=int, required=True)
    parser.add_argument("--launch", action="store_true", help="真正调用 CEF 拉起战斗端")
    parser.add_argument("--print-only", action="store_true")
    parser.add_argument("--ticket-timeout", type=float, default=8.0)
    args = parser.parse_args(argv)

    username, password = args.user, args.password
    if not username or not password:
        prof = _profile()
        username = username or str(prof.get("username") or "")
        password = password or str(prof.get("password") or "")
        args.server = args.server or str(prof.get("server") or "联通二区")
    if not username or not password:
        print("没有可用账号")
        return 2

    lobby = LobbySession(fetch_lobby_page(username, password, args.sid),
                         server_name=args.server)
    lobby.connect()
    try:
        lobby.enter_room(args.room)
        ticket = _wait_ticket(lobby, args.ticket_timeout)
        if not ticket:
            print("[!] 没拿到战斗票（房间不在开局状态）")
            return 1
        cfg = lobby.build_battle_launch_config(ticket)
        token = encode_launch_arg(cfg)
        print("战斗服:", cfg.battle_server_ip, cfg.battle_server_tcp_port)
        print("token 长度:", len(token))
        if args.print_only or not args.launch:
            print(token)
            return 0

        from . import cdp
        port = cdp.discover_port()
        print("CEF 端口:", port)
        if not port:
            print("[!] 没有微端调试端口（微端没开？）")
            return 1
        session = cdp.connect(port)
        expr = 'wdapp.startUnityClient("wdapp" + %s, 0, 0)' % _js_string(token)
        result = session.evaluate(expr)
        session.close()
        print("startUnityClient ->", result)
        return 0
    finally:
        try:
            lobby.close()
        except Exception:
            pass


def _js_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
