"""创建「非常规」官服房间：直接走 createRoom 协议，sceneId / ruleValue 是裸整数。

原理见 docs/room-nonstandard-analysis.md：
官方大厅只在 UI 下拉框里做「模式-地图-回合」白名单过滤，createRoom 只发裸整数，
服务端只拦「频道不支持该模式」，不校验地图/回合组合。故可拼出正常界面选不出的房间。

仅用于本地 / 授权测试环境。默认示例：raceType=2(爆破) + sceneId=88(沙漠狂潮) + ruleValue=20(20回合)。

用法（在 ssjj-tool 根目录）：
    python scripts/create_custom_room.py --sid 5 --race-type 2 --rule-type 2 \
        --scene-id 88 --rule-value 20 --limit 16 --name "20回合沙漠狂潮" --hold 20

凭据优先从工具箱保存的 quick_login 读取；没有就交互输入。也可 --user/--pass 直接给。
"""

from __future__ import annotations

import argparse
from getpass import getpass
import sys
import time
from pathlib import Path

# 允许从 ssjj-tool/scripts/ 直接运行，把仓库根加入 import 路径
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from protocol_client.session import LobbySession, fetch_lobby_page, LobbyError  # noqa: E402


def _load_profile() -> dict:
    try:
        from toolbox import quick_login  # type: ignore

        return quick_login.load_profile() or {}
    except Exception:
        return {}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="用 createRoom 协议创建非常规房间")
    ap.add_argument("--sid", type=int, default=5, help="区服 ID；5=联通二区")
    ap.add_argument("--user", default="")
    ap.add_argument("--pass", dest="password", default="")
    ap.add_argument("--server", default="联通二区")
    ap.add_argument("--race-type", type=int, default=2, help="模式；2=爆破战")
    ap.add_argument("--sub-race-type", type=int, default=0)
    ap.add_argument("--rule-type", type=int, default=2, help="规则类型；2=回合/分钟系")
    ap.add_argument("--rule-value", type=int, default=20, help="回合数等数值；非常规示例 20")
    ap.add_argument("--scene-id", type=int, default=88, help="地图 ID；88=沙漠狂潮")
    ap.add_argument("--limit", type=int, default=16, help="战斗人数")
    ap.add_argument("--observer", action="store_true", help="允许观战")
    ap.add_argument("--name", default="非常规测试房")
    ap.add_argument("--channel", type=int, default=0, help="频道 ID；0=自动选默认")
    ap.add_argument("--hold", type=int, default=0, help="创建成功后保持房间的秒数；0=立即退房")
    args = ap.parse_args(argv)

    user, pwd = args.user, args.password
    if not user or not pwd:
        prof = _load_profile()
        user = user or str(prof.get("username") or "")
        pwd = pwd or str(prof.get("password") or "")
    if not user:
        user = input("4399 账号: ").strip()
    if not pwd:
        pwd = getpass("4399 密码: ")
    if not user or not pwd:
        print("缺少账号或密码")
        return 2

    page = fetch_lobby_page(user, pwd, args.sid)
    lobby = LobbySession(page, server_name=args.server)
    lobby.connect()
    try:
        res = lobby.create_room(
            room_name=args.name,
            race_type=args.race_type,
            sub_race_type=args.sub_race_type,
            scene_id=args.scene_id,
            game_limit=args.limit,
            observer_flag=args.observer,
            rule_type=args.rule_type,
            rule_value=args.rule_value,
            channel_id=args.channel or None,
        )
        fn = res.get("functionName")
        params = res.get("parameters") or []
        ok = fn == "callBackJoinRoom" and bool(params) and params[0] == 1
        print(f"createRoom 回包: {fn}  status={params[0] if params else '?'}")
        if ok:
            room = lobby.current_room or {}
            print(
                "创建成功:",
                f"roomId={room.get('roomId')}",
                f"sceneId={room.get('sceneId')}",
                f"raceType={room.get('raceType')}",
                f"ruleType={room.get('ruleType')}",
                f"ruleValue={room.get('ruleValue')}",
                f"limitNumber={room.get('limitNumber')}",
            )
            if args.hold > 0:
                print(f"保持房间 {args.hold}s ...")
                time.sleep(args.hold)
        else:
            print("创建失败:", lobby.last_room_error or fn)
            return 1
        return 0
    finally:
        try:
            lobby.close()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (LobbyError, OSError, ValueError) as exc:
        print("客户端错误:", exc)
        raise SystemExit(1)
    except KeyboardInterrupt:
        raise SystemExit(130)
