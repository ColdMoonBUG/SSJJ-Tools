r"""大厅/冒险模式业务通道：端口角色路由、实时库存抓取、离线帧解码与严格校验的 RPC 调用。"""

from __future__ import annotations

import json
import pathlib
import time
from dataclasses import dataclass
from typing import Any, Iterable

from . import catalog, item_db, wire
from .amf3 import AmfError, decode_apc
from .server import BridgeServer, Call

LOBBY = "lobby"
RPG = "rpg"
YH = "yh"
UNKNOWN = "unknown"

ROLE_PORTS: dict[str, tuple[range, ...]] = {
    LOBBY: (range(2000, 2011),),
    RPG: (range(2201, 2202), range(2220, 2222)),
    YH: (range(2206, 2207), range(2300, 2304)),
}


def role_of(port: int) -> str:
    for role, ranges in ROLE_PORTS.items():
        for rng in ranges:
            if port in rng:
                return role
    return UNKNOWN


@dataclass
class FrameFile:
    path: str
    size: int
    length_field: int
    flag: int
    body: bytes
    apc: dict[str, Any] | None = None
    error: str = ""


def load_frame_file(path: str | pathlib.Path) -> FrameFile:
    p = str(path)
    with open(p, "rb") as handle:
        raw = handle.read()
    if len(raw) < 6:
        return FrameFile(p, len(raw), 0, 0, b"", None, "文件太短")
    length = int.from_bytes(raw[0:4], "big")
    flag = raw[4]
    body = raw[5:]
    if flag == wire.FLAG_ZLIB:
        import zlib

        try:
            body = zlib.decompress(body)
        except zlib.error as exc:
            return FrameFile(p, len(raw), length, flag, body, None, "zlib 解压失败: %s" % exc)
    try:
        apc = decode_apc(body)
    except (AmfError, ValueError) as exc:
        return FrameFile(p, len(raw), length, flag, body, None, "AMF3 解码失败: %s" % exc)
    return FrameFile(p, len(raw), length, flag, body, apc)


def storage_map_of(userdata: Any) -> dict[str, Any]:
    if isinstance(userdata, list) and userdata:
        userdata = userdata[0]
    if not isinstance(userdata, dict):
        return {}
    for key in ("storageMap", "storageMetaMap"):
        value = userdata.get(key)
        if isinstance(value, dict):
            return value
    inner = userdata.get("parameters")
    if isinstance(inner, list) and inner:
        return storage_map_of(inner[0])
    return {}


def userdata_to_items(userdata: Any) -> dict[str, dict[str, Any]]:
    """把 userdata.storageMap 规整为 {tid: {tid, name, type, amount, storage_ids, equip_pvp, equip_rpg}}。"""
    storage = storage_map_of(userdata)
    out: dict[str, dict[str, Any]] = {}
    for key, bean in storage.items():
        if not isinstance(bean, dict):
            continue
        tid_raw = bean.get("tid") if bean.get("tid") is not None else bean.get("id")
        if tid_raw is None:
            continue
        tid = str(int(tid_raw)) if isinstance(tid_raw, (int, float)) else str(tid_raw)
        itype = bean.get("type")
        try:
            itype_int = int(itype) if itype is not None else None
        except (TypeError, ValueError):
            itype_int = None

        resolved_name = item_db.resolve_name(
            tid,
            item_type=itype_int,
            existing_name=str(bean.get("name") or ""),
        )
        equip_bag = int(bean.get("equipedBag") or 0)
        equip_pvp = (equip_bag & 0xFFFF) if (equip_bag & 0xFFFF) < 1000 else -1
        equip_rpg = ((equip_bag >> 16) & 0xFFFF) if ((equip_bag >> 16) & 0xFFFF) < 1000 else -1

        item = out.setdefault(
            tid,
            {
                "tid": tid,
                "name": resolved_name,
                "type": itype_int,
                "amount": 0,
                "storage_ids": [],
                "equip_pvp": equip_pvp,
                "equip_rpg": equip_rpg,
            },
        )
        if resolved_name and not item["name"]:
            item["name"] = resolved_name
        try:
            amt = int(bean.get("amount") or 1)
        except (TypeError, ValueError):
            amt = 1
        item["amount"] += max(amt, 1)
        sid = bean.get("id")
        sid_str = str(int(sid)) if isinstance(sid, float) and sid.is_integer() else str(sid or key)
        item["storage_ids"].append(sid_str)
    return out


def load_offline_userdata(path: str | pathlib.Path) -> tuple[dict[str, Any], str]:
    """支持从 mp_userdata.json 或 ar_login_frame.bin 读取离线库存快照。"""
    p = pathlib.Path(path)
    if not p.is_file():
        raise FileNotFoundError("离线快照文件不存在: %s" % p)
    if p.suffix.lower() == ".json":
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("JSON 顶层不是对象")
        return data, "离线JSON"
    frame = load_frame_file(p)
    if frame.error or not frame.apc:
        raise ValueError(frame.error or "无法解码帧文件")
    params = frame.apc.get("parameters") or []
    if not params or not isinstance(params[0], dict):
        raise ValueError("帧文件里没有玩家数据对象")
    return params[0], "离线帧文件"


class BattleBridge:
    """在 BridgeServer 之上提供端口角色与冒险模式 RPC 能力。"""

    def __init__(self, server: BridgeServer | None = None, **kwargs: Any) -> None:
        self.server = server or BridgeServer(**kwargs)
        self.gcid: str = ""
        self.last_endpoints: dict[str, str] = {}
        self._hooks_installed = False

    def start(self) -> "BattleBridge":
        self.server.start()
        if not self._hooks_installed:
            self.server.on_any(self._track_endpoint)
            self.server.on("callbackUserEtherBeanInfo", self._absorb_ether)
            self._hooks_installed = True
        return self

    def stop(self) -> None:
        self.server.stop()

    def __enter__(self) -> "BattleBridge":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    @property
    def listening(self) -> bool:
        return self.server.listening

    @property
    def connected(self) -> int:
        return self.server.connected

    def _track_endpoint(self, call: Call) -> None:
        if call.ip == "0.0.0.0" and call.port == 0:
            return
        role = role_of(call.port)
        self.last_endpoints[role] = call.endpoint

    def _absorb_ether(self, call: Call) -> None:
        if not call.params or not isinstance(call.params[0], dict):
            return
        bean = call.params[0]
        for key in ("gCid", "gcid", "gcid_", "characterId"):
            value = bean.get(key)
            if isinstance(value, (int, float)) and value:
                self.gcid = str(int(value))
                break

    def endpoint_for(self, role: str = LOBBY, wait_seconds: float = 2.0) -> str:
        deadline = time.monotonic() + max(0.0, wait_seconds)
        while True:
            if role in self.last_endpoints:
                return self.last_endpoints[role]
            # 从已观察到的 endpoints 按端口角色推断
            for ep, _ts in sorted(self.server.endpoints.items(), key=lambda kv: kv[1], reverse=True):
                port = int(ep.rpartition(":")[2])
                if role_of(port) == role:
                    self.last_endpoints[role] = ep
                    return ep
            if time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        if self.server.endpoints:
            return max(self.server.endpoints.items(), key=lambda kv: kv[1])[0]
        raise RuntimeError("尚未捕获到大厅端点：请确保微端已登录并在大厅界面停留，再重试")

    def rpc(
        self,
        function: str,
        *params: Any,
        role: str = LOBBY,
        method: str = wire.METHOD_SEND,
        compress: bool = False,
        endpoint: str | None = None,
    ) -> int:
        if self.server.connected <= 0:
            raise RuntimeError("514 桥当前无微端连接，请先启动微端并点击「启动并注入」")
        ep = endpoint or self.endpoint_for(role)
        return self.server.send_call(
            function, list(params), endpoint=ep, method=method, compress=compress
        )

    def recv(self, function: str, *params: Any, role: str = LOBBY) -> int:
        return self.rpc(function, *params, role=role, method=wire.METHOD_RECV)

    def storage_snapshot(self, timeout: float = 12.0, live: bool = True) -> dict[str, Any]:
        """请求实时库存并等待新版本帧到达（live 超时一半时自动降级试 GetStorageMap）。"""
        if not self.server.wait_connected(timeout=min(3.0, timeout * 0.4)):
            raise RuntimeError("514 桥尚未收到微端连接：请先启动官方微端登录大厅，再点击「启动并注入」")

        before_ver = self.server.storage_version
        cmd = "GetStorageMapLive" if live else "GetStorageMap"
        sent = self.server.send_command(cmd)
        if sent <= 0:
            raise RuntimeError("发送库存命令失败：无有效连接")

        first_wait = timeout * 0.6 if live else timeout
        if self.server.wait_storage_update(before_ver, timeout=first_wait):
            return self.server.userdata or {}

        if live:
            # 内存实时扫描超时时，自动尝试登录快照兜底
            self.server.send_command("GetStorageMap")
            if self.server.wait_storage_update(before_ver, timeout=max(1.0, timeout - first_wait)):
                return self.server.userdata or {}

        if self.server.userdata:
            return self.server.userdata
        raise TimeoutError("等待库存数据超时（%.1fs）：请确认微端已完成角色登录进入大厅" % timeout)

    # ------------------------------------------------------------ 已按 MainWindow.cs 校验的冒险 RPC
    def dragoon_equip(self, bag_id: int, storage_id: str) -> int:
        """dragoonEquip(bagId: int, storageId: str) — 见 MainWindow.cs:3091-3093。"""
        return self.rpc("dragoonEquip", int(bag_id), str(storage_id))

    def dragoon_into_battle(self, equip_slot: int = 0) -> int:
        """dragoonIntoBattle(nowequip: int) — 见 MainWindow.cs:3095-3096。"""
        return self.rpc("dragoonIntoBattle", int(equip_slot))

    def use_storage_pack(self, storage_id: str, count: int = 1) -> int:
        """useStoragePack(storageId: str, count: int) — 见 MainWindow.cs:2131-2136。"""
        return self.rpc("useStoragePack", str(storage_id), max(1, int(count)))

    def decompose_dragoon_chips(self, storage_ids: Iterable[str]) -> int:
        """getDragoonChipDecompose([storageId], False) — 见 MainWindow.cs:11082-11085。"""
        total = 0
        for sid in storage_ids:
            total += self.rpc("getDragoonChipDecompose", [str(sid)], False)
        return total

    def restructure_dragoon_chips(self, storage_ids: Iterable[str]) -> tuple[int, int]:
        """getDragoonChipRestructure([id1, id2, id3]) — 见 MainWindow.cs:11157-11166。

        返回 (合成组数, 发送连接总次数)。
        """
        ids = [str(sid) for sid in storage_ids if str(sid)]
        groups = len(ids) // 3
        if groups == 0:
            raise ValueError("芯片合成每次至少需要选中 3 枚芯片（当前 %d 枚）" % len(ids))
        sent = 0
        for i in range(groups):
            triple = ids[3 * i : 3 * i + 3]
            sent += self.rpc("getDragoonChipRestructure", triple)
        return groups, sent

    def battle_rpcs(self) -> dict[str, list[str]]:
        return catalog.battle_related()
