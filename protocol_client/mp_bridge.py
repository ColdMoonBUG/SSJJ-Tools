r"""514 桥接工具箱兼容层（底层实现已完全迁移至 ``services.bridge``）。

保留本模块与 CLI 入口以兼容既有脚本与 ``skin_sync`` 调用，完全自包含于本仓库。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import threading
import time
from typing import Any

from core import paths
from services.bridge import (
    BattleBridge,
    BridgeServer,
    catalog as mp_catalog,
    inject as bridge_inject,
    userdata_to_items,
)

SKIN_TYPES = (8, 9)


def payload_dll() -> pathlib.Path:
    return bridge_inject.payload_dll()


def weapon_catalog_path() -> pathlib.Path:
    return paths.weapon_catalog_path()


def available() -> bool:
    return True


def status() -> dict[str, Any]:
    dll = payload_dll()
    info: dict[str, Any] = {
        "available": True,
        "payload": str(dll),
        "payload_exists": dll.is_file(),
        "process": None,
        "injected": None,
        "port": 514,
        "catalog": mp_catalog.summary(),
    }
    tmp = BridgeServer()
    try:
        tmp.start()
        info["port_free"] = True
    except OSError as exc:
        info["port_free"] = False
        info["port_error"] = str(exc)
    finally:
        tmp.stop()
    try:
        pid = bridge_inject.find_pid("AirLobbyPreloader.exe")
        info["process"] = pid
        info["injected"] = bridge_inject.module_loaded(pid, dll.name)
    except Exception as exc:  # noqa: BLE001
        info["process_error"] = str(exc)
    return info


def inject(dll: str | None = None) -> dict[str, Any]:
    return bridge_inject.inject(dll)


class Bridge:
    """常驻桥（后台线程），兼容既有调用。"""

    def __init__(self, host: str = "0.0.0.0", port: int = 514) -> None:
        self._host = host
        self._port = port
        self._bridge: BattleBridge | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._bridge is not None and self._bridge.listening

    def start(self) -> "Bridge":
        with self._lock:
            if self._bridge is None:
                self._bridge = BattleBridge(host=self._host, port=self._port).start()
        return self

    def stop(self) -> None:
        with self._lock:
            if self._bridge is not None:
                self._bridge.stop()
                self._bridge = None

    def __enter__(self) -> "Bridge":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    @property
    def inner(self) -> BattleBridge:
        if self._bridge is None:
            raise RuntimeError("桥没启动：先 Bridge().start()")
        return self._bridge

    def snapshot(self, live: bool = True, timeout: float = 10.0) -> dict[str, Any]:
        userdata = self.inner.storage_snapshot(timeout=timeout, live=live)
        return to_items(userdata)

    def rpc(self, function: str, *params: Any, method: str = "send") -> int:
        return self.inner.rpc(function, *params, method=method)


def to_items(userdata: Any) -> dict[str, Any]:
    return userdata_to_items(userdata)


def unknown_skins(items: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        cat = json.loads(weapon_catalog_path().read_text(encoding="utf-8-sig"))
        known_names = {str(s.get("name")) for s in cat.get("skins", [])}
    except Exception:
        known_names = set()
    from .skin_aliases import name_for_tid

    out = []
    for tid, item in items.items():
        if item.get("type") not in SKIN_TYPES:
            continue
        name = item.get("name") or name_for_tid(tid)
        if not name:
            out.append({"tid": tid, "name": "", "reason": "库存里没有名字，也没有补录"})
        elif name not in known_names:
            out.append({"tid": tid, "name": name, "reason": "名字不在 catalog 皮肤表里"})
    return out


def apply_candidates(candidates: list[dict[str, Any]]) -> int:
    from .skin_aliases import add_tid_name

    changed = 0
    for item in candidates:
        name = item.get("name")
        tid = item.get("tid")
        if name and tid and add_tid_name(tid, name):
            changed += 1
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mp_bridge", description="514 桥接工具箱适配")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")

    p_inject = sub.add_parser("inject")
    p_inject.add_argument("--dll", default="")

    p_watch = sub.add_parser("watch")
    p_watch.add_argument("--seconds", type=float, default=60)

    p_snap = sub.add_parser("snapshot")
    p_snap.add_argument("--live", action="store_true")
    p_snap.add_argument("--out", default="")
    p_snap.add_argument("--timeout", type=float, default=10.0)

    p_disc = sub.add_parser("discover")
    p_disc.add_argument("--apply", action="store_true")
    p_disc.add_argument("--timeout", type=float, default=10.0)

    p_rpc = sub.add_parser("rpc")
    p_rpc.add_argument("function")
    p_rpc.add_argument("--params", default="")
    p_rpc.add_argument("--method", default="send", choices=["send", "recv"])

    args = parser.parse_args(argv)
    if args.command == "status":
        print(json.dumps(status(), ensure_ascii=False, indent=1))
        return 0
    if args.command == "inject":
        print(json.dumps(inject(args.dll or None), ensure_ascii=False, indent=1))
        return 0
    if args.command == "watch":
        with BattleBridge() as battle:
            print("listening on 514, %.0fs" % args.seconds)
            deadline = time.time() + args.seconds
            seen = 0
            while time.time() < deadline:
                time.sleep(0.3)
                while seen < len(battle.server.history):
                    call = battle.server.history[seen]
                    seen += 1
                    print("%s %s %s" % (call.endpoint, call.direction, call.function))
        return 0
    if args.command == "snapshot":
        with Bridge() as bridge:
            items = bridge.snapshot(live=args.live, timeout=args.timeout)
        print("items=%d" % len(items))
        if args.out:
            pathlib.Path(args.out).write_text(
                json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8"
            )
            print("-> %s" % args.out)
        else:
            print(json.dumps(dict(list(items.items())[:20]), ensure_ascii=False, indent=1))
        return 0
    if args.command == "discover":
        with Bridge() as bridge:
            items = bridge.snapshot(live=True, timeout=args.timeout)
        cands = unknown_skins(items)
        print(json.dumps(cands, ensure_ascii=False, indent=1))
        if args.apply:
            print("written=%d" % apply_candidates(cands))
        return 0
    if args.command == "rpc":
        params = json.loads(args.params) if args.params else []
        if not isinstance(params, list):
            params = [params]
        with Bridge() as bridge:
            sent = bridge.rpc(args.function, *params, method=args.method)
        print("-> %d 连接" % sent)
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
