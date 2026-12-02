"""快速进出房间：测量 joinRoom / leaveRoom 的往返，用来复刻「秒进秒出」。

为什么是房间层而不是战斗层：拉起 Unity 战斗端要十几秒，而 joinRoom/leaveRoom
只是大厅频道上的一次 RPC。所以“1~2 秒进出一次”必然是房间层动作。

用法（需要先在工具箱里保存过账号密码，或用 --user/--pass 直接给）：

    python -m protocol_client.rapid_room --sid 5 --room <房间ID> --cycles 20
    python -m protocol_client.rapid_room --sid 5 --search-only        # 只列出可进房间
    python -m protocol_client.rapid_room --sid 5 --room <ID> --cycles 50 --drop-hook

--drop-hook 会在每次进房后多等一个 --drop-ms（默认 250ms），
给“进房 → 丢枪 → 退房 → 再进”留出动作窗口。

输出每一轮的 enter/leave 耗时，最后给分位数，直接回答“最快能多快”。
"""

from __future__ import annotations

import argparse
from datetime import datetime
import statistics
import sys
import time

from .session import LobbyError, LobbySession


def _session(sid: int, username: str, password: str, server_name: str) -> LobbySession:
    from .session import fetch_lobby_page
    page = fetch_lobby_page(username, password, sid)
    lobby = LobbySession(page, server_name=server_name)
    lobby.connect()
    return lobby


def _load_profile() -> dict:
    try:
        from toolbox import quick_login  # type: ignore
        return quick_login.load_profile() or {}
    except Exception:
        return {}


def _pick_room(lobby: LobbySession, race_type: int) -> int:
    rooms = lobby.search_rooms(race_type, 0, 0)
    for row in rooms:
        if not isinstance(row, dict):
            continue
        if row.get("gameStatus") == 0 and not row.get("isEncrypt") and row.get("isJoin"):
            return int(row.get("roomId") or 0)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="joinRoom/leaveRoom 往返基准")
    parser.add_argument("--sid", type=int, default=5)
    parser.add_argument("--user", default="")
    parser.add_argument("--pass", dest="password", default="")
    parser.add_argument("--server", default="联通二区")
    parser.add_argument("--room", type=int, default=0, help="房间 ID；不给就自动挑一个等待中的房间")
    parser.add_argument("--race-type", type=int, default=2)
    parser.add_argument("--cycles", type=int, default=10)
    parser.add_argument("--drop-ms", type=int, default=0, help="每次进房后额外停留的毫秒")
    parser.add_argument("--search-only", action="store_true")
    args = parser.parse_args(argv)

    username, password = args.user, args.password
    if not username or not password:
        prof = _load_profile()
        username = username or str(prof.get("username") or "")
        password = password or str(prof.get("password") or "")
        args.server = args.server or str(prof.get("server") or "联通二区")
    if not username or not password:
        print("没有可用账号：先在工具箱保存密码，或传 --user/--pass")
        return 2

    lobby = _session(args.sid, username, password, args.server)
    try:
        rooms = lobby.search_rooms(args.race_type, 0, 0)
        print(f"房间数: {len(rooms)}")
        room_id = args.room or _pick_room(lobby, args.race_type)
        if args.search_only or not room_id:
            for row in rooms[:20]:
                if isinstance(row, dict):
                    print("  %d  %s/%s  %s" % (
                        int(row.get("roomId") or 0), row.get("accessNumber"),
                        row.get("limitNumber"), str(row.get("roomName"))[:24]))
            return 0 if room_id else 1
        print(f"目标房间: {room_id}")

        enters: list[float] = []
        leaves: list[float] = []
        started = time.perf_counter()
        for i in range(max(1, args.cycles)):
            t0 = time.perf_counter()
            try:
                joined = lobby.enter_room(room_id)
                ok = bool(joined)
            except (LobbyError, OSError, ValueError) as exc:
                print(f"  第{i+1}轮进房失败: {type(exc).__name__}: {exc}")
                break
            t1 = time.perf_counter()
            if args.drop_ms > 0:
                time.sleep(args.drop_ms / 1000.0)
            t2 = time.perf_counter()
            try:
                lobby.leave_room()
            except (LobbyError, OSError):
                pass
            t3 = time.perf_counter()
            enters.append(t1 - t0)
            leaves.append(t3 - t2)
            print("  第%2d轮 enter=%4.0fms leave=%4.0fms 合计=%4.0fms ok=%s"
                  % (i + 1, (t1 - t0) * 1000, (t3 - t2) * 1000,
                     (t3 - t0) * 1000, ok))
        total = time.perf_counter() - started
        if enters:
            def q(values: list[float], frac: float) -> float:
                ordered = sorted(values)
                return ordered[min(len(ordered) - 1, int(len(ordered) * frac))] * 1000
            print("\n=== 汇总 ===")
            print("轮次: %d  总耗时: %.1fs  平均每轮: %.0fms"
                  % (len(enters), total, total / len(enters) * 1000))
            print("enter  中位=%.0fms p90=%.0fms max=%.0fms"
                  % (statistics.median(enters) * 1000, q(enters, 0.9), max(enters) * 1000))
            print("leave  中位=%.0fms p90=%.0fms max=%.0fms"
                  % (statistics.median(leaves) * 1000, q(leaves, 0.9), max(leaves) * 1000))
        return 0
    finally:
        try:
            lobby.close()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
