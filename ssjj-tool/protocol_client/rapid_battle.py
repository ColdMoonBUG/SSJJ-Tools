"""快速重进对局：测量「退出房间 → 再进 → 战斗端连上」全链路耗时。

丢枪发生在战斗端里（按 G），所以要刷枪必须重进对局。
官方冷启动一次战斗端约 2.4 秒（日志实测：19:39:05.7 进局 → 19:39:08.1 Connect Tcp）。

关键前提：重进时要拿到新的战斗票据，而票据由服务端在对局开始时推送
（`callBackStartGame` → pending_battle_ticket）。所以目标房间必须**正在对局中**，
否则只能进房间、拿不到票、拉不起战斗端。

    python -m protocol_client.rapid_battle --sid 5 --room <房间ID> --cycles 1
    python -m protocol_client.rapid_battle --sid 5 --auto-room     # 自动挑一个对局中的房间
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from .session import LobbySession, fetch_lobby_page


def _profile() -> dict:
    try:
        from toolbox import quick_login  # type: ignore
        return quick_login.load_profile() or {}
    except Exception:
        return {}


def _battle_log() -> Path | None:
    roots = (r"D:\SSJJ-4399\battle", r"C:\SSJJ-4399\battle",
             r"D:\Program Files\SSJJ-4399\battle",
             r"C:\Program Files (x86)\Wooduan\SSJJ-4399\battle")
    for root in roots:
        base = Path(root)
        if not base.is_dir():
            continue
        for pattern in ("5_*/log/debug.log", "*/log/debug.log"):
            hits = sorted(base.glob(pattern))
            if hits:
                return max(hits, key=lambda p: p.stat().st_mtime)
    return None


def _connect_count(log: Path | None) -> int:
    if not log or not log.exists():
        return 0
    try:
        return log.read_text(encoding="utf-8", errors="ignore").count(
            "Connect Tcp,Now Send LoginData")
    except OSError:
        return 0


def _wait_connect(log: Path | None, before: int, timeout: float) -> float | None:
    started = time.perf_counter()
    while time.perf_counter() - started < timeout:
        if _connect_count(log) > before:
            return time.perf_counter() - started
        time.sleep(0.05)
    return None


def _playing_room(lobby: LobbySession, race_type: int) -> int:
    for row in lobby.search_rooms(race_type, 0, 0):
        if not isinstance(row, dict):
            continue
        if row.get("gameStatus") not in (0, None) and not row.get("isEncrypt"):
            count = int(row.get("accessNumber") or 0)
            limit = int(row.get("limitNumber") or 0)
            if limit and count < limit:
                print("  选中对局中房间: %d  %s/%s" % (int(row.get("roomId") or 0), count, limit))
                return int(row.get("roomId") or 0)
    return 0


def _wait_ticket(lobby: LobbySession, timeout: float) -> dict | None:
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


REJOIN_RPCS = ("reconnectGame", "reconnectGameByRoomId", "resumeGame",
               "resumeRaceGame", "loginBattle", "startGame")


def _probe_rpcs(lobby: LobbySession, room_id: int, per_rpc: float) -> None:
    """逐个试「回到对局」类 RPC，看哪个会回 callBackStartGame（新票）。"""
    from .session import _send, read_packet
    import select as _select

    print("房间 %d，逐个试 RPC（频道连接 / 大厅主连接 各一次）：" % room_id)
    for sock_label, sock in (("channel", lobby.channel), ("main", lobby.main)):
        if sock is None:
            print("  [%s] 连接不在" % sock_label)
            continue
        for name in REJOIN_RPCS:
            with lobby.lock:
                lobby.pending_battle_ticket = None
                try:
                    if name == "reconnectGameByRoomId":
                        _send(sock, name, [room_id])
                    else:
                        _send(sock, name, [])
                except Exception as exc:
                    print("  [%s] %-22s 发送失败 %s" % (sock_label, name, type(exc).__name__))
                    continue
                got = None
                replies: list[str] = []
                deadline = time.time() + per_rpc
                while time.time() < deadline and not got:
                    try:
                        readable, _, _ = _select.select([sock], [], [], 0.12)
                    except (OSError, ValueError):
                        break
                    if not readable:
                        continue
                    try:
                        msg = read_packet(sock)
                    except (OSError, ValueError):
                        break
                    if isinstance(msg, dict):
                        replies.append(str(msg.get("functionName")))
                        lobby._handle_channel_push(msg)
                        got = lobby.pending_battle_ticket
                print("  [%s] %-22s 回包=%s 票=%s"
                      % (sock_label, name, ",".join(replies[:4]) or "无",
                         "有" if got else "无"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="重进对局全链路计时")
    parser.add_argument("--sid", type=int, default=5)
    parser.add_argument("--user", default="")
    parser.add_argument("--pass", dest="password", default="")
    parser.add_argument("--server", default="联通二区")
    parser.add_argument("--room", type=int, default=0)
    parser.add_argument("--auto-room", action="store_true", help="自动挑一个正在对局的房间")
    parser.add_argument("--race-type", type=int, default=2)
    parser.add_argument("--cycles", type=int, default=1)
    parser.add_argument("--ticket-timeout", type=float, default=10.0)
    parser.add_argument("--probe-rpcs", action="store_true", help="probe rejoin RPCs")
    parser.add_argument("--per-rpc", type=float, default=1.5)
    parser.add_argument("--connect-timeout", type=float, default=25.0)
    args = parser.parse_args(argv)

    username, password = args.user, args.password
    if not username or not password:
        prof = _profile()
        username = username or str(prof.get("username") or "")
        password = password or str(prof.get("password") or "")
        args.server = args.server or str(prof.get("server") or "联通二区")
    if not username or not password:
        print("没有可用账号：先在工具箱保存密码，或传 --user/--pass")
        return 2

    lobby = LobbySession(fetch_lobby_page(username, password, args.sid),
                         server_name=args.server)
    lobby.connect()
    log = _battle_log()
    print("战斗日志:", log)
    try:
        room_id = args.room
        if not room_id and args.auto_room:
            room_id = _playing_room(lobby, args.race_type)
        if not room_id:
            print("没有指定房间，也没有可用对局中房间（用 --room 或 --auto-room）")
            return 1

        if args.probe_rpcs:
            lobby.enter_room(room_id)
            _probe_rpcs(lobby, room_id, args.per_rpc)
            return 0

        for cycle in range(max(1, args.cycles)):
            print("\n=== 第 %d 轮 ===" % (cycle + 1))
            if lobby.joined_room:
                t = time.perf_counter()
                lobby.leave_room()
                print("  退房      %5.0fms" % ((time.perf_counter() - t) * 1000))

            t0 = time.perf_counter()
            lobby.enter_room(room_id)
            print("  进房      %5.0fms" % ((time.perf_counter() - t0) * 1000))

            ticket = _wait_ticket(lobby, 1.5)
            if not ticket:
                # 被动等不到就主动按「进战斗」：再发一次 startGame
                try:
                    ticket = lobby.request_rejoin_ticket(args.ticket_timeout)
                except Exception as exc:
                    print("  [!] startGame 失败:", type(exc).__name__, exc)
            if not ticket:
                print("  [!] %.0fs 内没拿到战斗票据（房间不在对局中？）" % args.ticket_timeout)
                continue
            print("  票据      %5.0fms" % ((time.perf_counter() - t0) * 1000))

            before = _connect_count(log)
            t1 = time.perf_counter()
            res = lobby.launch_battle_from_ticket(ticket)
            if not res.get("ok"):
                print("  [!] 拉起战斗端失败:", res.get("error"))
                return 1
            print("  拉起进程  %5.0fms  pid=%s"
                  % ((time.perf_counter() - t1) * 1000, res.get("pid")))

            took = _wait_connect(log, before, args.connect_timeout)
            if took is None:
                print("  [!] %.0fs 内没等到战斗端连上" % args.connect_timeout)
            else:
                print("  连上战斗服 %5.0fms" % (took * 1000))
            print("  合计      %5.0fms" % ((time.perf_counter() - t1) * 1000))
        return 0
    finally:
        try:
            lobby.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
