r"""冒险模式业务模块（features.adventure）。

统一封装 514 桥生命周期、微端注入、实时/离线库存读取、物品中文名解析、
严格参数校验的 RPC 动作以及模型资产查询。所有方法返回 ``ServiceResult``。
"""

from __future__ import annotations

import json
import os
import pathlib
import socket
import threading
import time
from typing import Any

from core import ServiceResult, get_logger, lifecycle
from services import data as data_svc
from services.bridge import (
    BattleBridge,
    InjectError,
    catalog,
    inject as bridge_inject,
    item_db,
    load_offline_userdata,
    userdata_to_items,
)

log = get_logger("features.adventure")

EQUIP_TYPES = (1, 11)
PACK_TYPES = (4, 9, 10, 12, 14, 21, 23)
CHIP_TYPES = (6, 13)


def _port_is_free(port: int, host: str = "127.0.0.1") -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


class AdventureService:
    """进程内单例：统一管理 514 桥接服务端与冒险模式操作。"""

    def __init__(self, port: int = 514, host: str = "0.0.0.0") -> None:
        self._port = port
        self._host = host
        self._lock = threading.RLock()
        self._bridge: BattleBridge | None = None

    @property
    def bridge(self) -> BattleBridge | None:
        with self._lock:
            return self._bridge

    def ensure_started(self) -> ServiceResult:
        with self._lock:
            if self._bridge is not None and self._bridge.listening:
                return ServiceResult.success(
                    {"port": self._bridge.server.bound_port, "connected": self._bridge.connected},
                    message="514 桥接服务已在监听",
                )
            try:
                bb = BattleBridge(host=self._host, port=self._port)
                bb.start()
                self._bridge = bb
                return ServiceResult.success(
                    {"port": bb.server.bound_port, "connected": bb.connected},
                    message="514 桥接服务已启动（端口 %d）" % bb.server.bound_port,
                )
            except OSError as exc:
                return ServiceResult.failure(
                    "启动 514 桥接服务失败（端口 %d 可能被其他程序占用）：%s" % (self._port, exc),
                    code="PORT_BUSY",
                )

    def stop(self) -> ServiceResult:
        with self._lock:
            bb = self._bridge
            self._bridge = None
        if bb is not None:
            try:
                bb.stop()
            except Exception as exc:  # noqa: BLE001
                log.warning("stop adventure bridge error: %r", exc)
        return ServiceResult.success(message="514 桥接服务已停止")

    def get_status(self) -> ServiceResult:
        dll = bridge_inject.payload_dll()
        with self._lock:
            bb = self._bridge
            listening = bool(bb and bb.listening)
            connected = bb.connected if listening and bb else 0
            endpoints = sorted(bb.server.endpoints.keys()) if listening and bb else []
            storage_source = bb.server.storage_source if listening and bb else ""
            storage_version = bb.server.storage_version if listening and bb else 0

        port_free = False if listening else _port_is_free(self._port)
        pid = None
        injected = None
        process_error = ""
        try:
            pid = bridge_inject.find_pid()
            injected = bridge_inject.module_loaded(pid, dll.name)
        except InjectError as exc:
            process_error = str(exc)
        except Exception as exc:  # noqa: BLE001
            process_error = str(exc)

        if not dll.is_file():
            hint = "缺少桥接 DLL（assets/bridge/aressoul.dll），请重新部署工具箱"
        elif connected > 0:
            hint = "桥已联通（%d 个连接，已捕获 %d 个端点），可直接刷新库存或执行操作" % (
                connected,
                len(endpoints),
            )
        elif injected and listening:
            hint = "DLL 已注入且 514 桥监听中；若连接数仍为 0，请在大厅切换界面或重启微端后重连"
        elif injected and not listening:
            hint = "微端已注入但本工具箱 514 桥未启动，点击「启动并注入」即可接管连接"
        elif pid:
            hint = "检测到微端进程（PID %d），点击「启动并注入」即可建立通道" % pid
        else:
            hint = "请先启动官方微端并登录进入大厅，再点击「启动并注入」"

        info = {
            "available": True,
            "payload": str(dll),
            "payload_exists": dll.is_file(),
            "port": self._port,
            "listening": listening,
            "port_free": port_free,
            "connected": connected,
            "endpoints": endpoints,
            "process": pid,
            "injected": injected,
            "process_error": process_error,
            "catalog": catalog.summary(),
            "assets": data_svc.asset_summary(),
            "storage_source": storage_source,
            "storage_version": storage_version,
            "hint": hint,
        }
        return ServiceResult.success(info, message=hint)

    def start_and_inject(self, wait_connect: float = 2.5) -> ServiceResult:
        """正确时序：先启动 514 TCP 监听，再将 aressoul.dll 注入微端，最后短暂等待连接上线。"""
        started = self.ensure_started()
        if not started.ok:
            return started

        try:
            res = bridge_inject.inject()
        except InjectError as exc:
            return ServiceResult.failure(str(exc), code="INJECT_FAILED")
        except Exception as exc:  # noqa: BLE001
            return ServiceResult.failure("注入异常：%s" % exc, code="INJECT_ERROR")

        bb = self.bridge
        connected = 0
        if bb is not None and wait_connect > 0:
            bb.server.wait_connected(timeout=wait_connect)
            connected = bb.connected

        already = bool(res.get("already_loaded"))
        pid = res.get("pid")
        if connected > 0:
            msg = "桥已联通（PID=%s，已连接 %d 个微端通道）" % (pid, connected)
        elif already:
            msg = "DLL 已存在于微端（PID=%s）；若尚未连接，请在大厅触发任意请求或重启微端" % pid
        else:
            msg = "注入成功（PID=%s，模块基址 %s），正在等待微端连入 514 端口" % (
                pid,
                res.get("module_base"),
            )
        return ServiceResult.success(
            {**res, "connected": connected},
            message=msg,
        )

    def load_storage(self, live: bool = True, timeout: float = 12.0) -> ServiceResult:
        started = self.ensure_started()
        if not started.ok:
            return started
        bb = self.bridge
        assert bb is not None
        try:
            userdata = bb.storage_snapshot(timeout=timeout, live=live)
            items = userdata_to_items(userdata)
            source = bb.server.storage_source or ("内存实时" if live else "登录快照")
            player = str(userdata.get("playerName") or "") if isinstance(userdata, dict) else ""
            return ServiceResult.success(
                {
                    "items": items,
                    "count": len(items),
                    "source": source,
                    "player": player,
                    "connected": bb.connected,
                },
                message="已载入 %d 件物品（来源：%s%s）"
                % (len(items), source, (" · 角色 " + player) if player else ""),
            )
        except Exception as exc:  # noqa: BLE001
            return ServiceResult.failure(str(exc), code="STORAGE_FAILED")

    def load_offline_snapshot(self, path: str | pathlib.Path | None = None) -> ServiceResult:
        candidates = (
            [pathlib.Path(path)]
            if path
            else [
                pathlib.Path(r"C:\mp_userdata.json"),
                pathlib.Path(r"C:\ar_login_frame.bin"),
                pathlib.Path(r"D:\login_frame.bin"),
            ]
        )
        chosen = next((p for p in candidates if p.is_file()), None)
        if chosen is None:
            return ServiceResult.failure(
                "未找到离线库存快照（已检查：%s）" % "、".join(str(p) for p in candidates),
                code="OFFLINE_NOT_FOUND",
            )
        try:
            userdata, source = load_offline_userdata(chosen)
            items = userdata_to_items(userdata)
            if not items:
                return ServiceResult.failure("离线文件 %s 中不包含有效 storageMap" % chosen, code="EMPTY")
            player = str(userdata.get("playerName") or "")
            return ServiceResult.success(
                {
                    "items": items,
                    "count": len(items),
                    "source": "%s (%s)" % (source, chosen.name),
                    "player": player,
                },
                message="已导入离线快照 %s：%d 件物品" % (chosen.name, len(items)),
            )
        except Exception as exc:  # noqa: BLE001
            return ServiceResult.failure("读取离线快照失败：%s" % exc, code="OFFLINE_ERROR")

    def _require_connected_bridge(self) -> tuple[BattleBridge | None, ServiceResult | None]:
        bb = self.bridge
        if bb is None or not bb.listening:
            return None, ServiceResult.failure("请先点击「启动并注入」并刷新库存", code="NOT_STARTED")
        if bb.connected <= 0:
            return None, ServiceResult.failure(
                "514 桥当前无微端连接，请确认微端已登录大厅并完成注入", code="NOT_CONNECTED"
            )
        return bb, None

    def equip_items(self, items: list[dict[str, Any]], bag_id: int = 0) -> ServiceResult:
        bb, err = self._require_connected_bridge()
        if err is not None:
            return err
        assert bb is not None
        chosen = [it for it in items if it.get("type") in EQUIP_TYPES]
        if not chosen:
            return ServiceResult.failure("请先选中武器或龙骑兵条目（当前选中项无可用装备）", code="NO_SELECTION")
        sent = 0
        errors: list[str] = []
        for item in chosen:
            sid = (item.get("storage_ids") or [str(item.get("tid") or "")])[0]
            try:
                sent += bb.dragoon_equip(bag_id, sid)
            except Exception as exc:  # noqa: BLE001
                errors.append("%s: %s" % (item.get("name") or sid, exc))
        if sent == 0 and errors:
            return ServiceResult.failure("一键装备发送失败：" + "；".join(errors[:3]), code="RPC_FAILED")
        return ServiceResult.success(
            {"count": len(chosen), "sent": sent, "bag_id": bag_id, "errors": errors},
            message="已发送装备请求：%d 件 → 背包 %d（%d 连接）" % (len(chosen), bag_id, sent),
        )

    def enter_battle(self, equip_slot: int = 0) -> ServiceResult:
        bb, err = self._require_connected_bridge()
        if err is not None:
            return err
        assert bb is not None
        try:
            sent = bb.dragoon_into_battle(equip_slot)
            return ServiceResult.success(
                {"equip_slot": equip_slot, "sent": sent},
                message="已发送进战斗请求（槽位 %d，%d 连接）" % (equip_slot, sent),
            )
        except Exception as exc:  # noqa: BLE001
            return ServiceResult.failure("发送进战斗请求失败：%s" % exc, code="RPC_FAILED")

    def open_packs(self, items: list[dict[str, Any]], open_all: bool = False) -> ServiceResult:
        bb, err = self._require_connected_bridge()
        if err is not None:
            return err
        assert bb is not None
        chosen = [it for it in items if it.get("type") in PACK_TYPES]
        if not chosen:
            return ServiceResult.failure("请先选中礼包 / 皮肤箱 / 宝箱类条目", code="NO_SELECTION")
        sent = 0
        opened_items = 0
        errors: list[str] = []
        for item in chosen:
            sid = (item.get("storage_ids") or [str(item.get("tid") or "")])[0]
            count = max(1, int(item.get("amount") or 1)) if open_all else 1
            try:
                sent += bb.use_storage_pack(sid, count)
                opened_items += count
            except Exception as exc:  # noqa: BLE001
                errors.append("%s: %s" % (item.get("name") or sid, exc))
        if sent == 0 and errors:
            return ServiceResult.failure("开启礼包失败：" + "；".join(errors[:3]), code="RPC_FAILED")
        return ServiceResult.success(
            {"packs": len(chosen), "total_count": opened_items, "sent": sent, "errors": errors},
            message="已发送开启礼包请求：%d 种共 %d 个（%d 连接）" % (len(chosen), opened_items, sent),
        )

    def decompose_chips(self, items: list[dict[str, Any]]) -> ServiceResult:
        bb, err = self._require_connected_bridge()
        if err is not None:
            return err
        assert bb is not None
        chosen = [it for it in items if it.get("type") in CHIP_TYPES]
        if not chosen:
            return ServiceResult.failure("请先选中芯片或龙骑芯片条目", code="NO_SELECTION")
        sids: list[str] = []
        for item in chosen:
            for sid in item.get("storage_ids") or [str(item.get("tid") or "")]:
                if sid:
                    sids.append(str(sid))
        try:
            sent = bb.decompose_dragoon_chips(sids)
            return ServiceResult.success(
                {"chips": len(sids), "sent": sent},
                message="已发送芯片分解请求：%d 枚（%d 连接）" % (len(sids), sent),
            )
        except Exception as exc:  # noqa: BLE001
            return ServiceResult.failure("发送芯片分解请求失败：%s" % exc, code="RPC_FAILED")

    def restructure_chips(self, items: list[dict[str, Any]]) -> ServiceResult:
        bb, err = self._require_connected_bridge()
        if err is not None:
            return err
        assert bb is not None
        chosen = [it for it in items if it.get("type") in CHIP_TYPES]
        sids: list[str] = []
        for item in chosen:
            for sid in item.get("storage_ids") or [str(item.get("tid") or "")]:
                if sid:
                    sids.append(str(sid))
        if len(sids) < 3:
            return ServiceResult.failure(
                "芯片合成每次需要 3 枚芯片（当前有效芯片 %d 枚）" % len(sids),
                code="NEED_THREE_CHIPS",
            )
        try:
            groups, sent = bb.restructure_dragoon_chips(sids)
            return ServiceResult.success(
                {"groups": groups, "chips_used": groups * 3, "sent": sent},
                message="已发送芯片合成请求：%d 组（消耗 %d 枚，%d 连接）" % (groups, groups * 3, sent),
            )
        except Exception as exc:  # noqa: BLE001
            return ServiceResult.failure("发送芯片合成请求失败：%s" % exc, code="RPC_FAILED")

    def inspect_weapon_assets(self, item: dict[str, Any]) -> ServiceResult:
        """正确按 tid / 名称 查 weapon_catalog 代码，再定位模型包与包内资产。"""
        tid = str(item.get("tid") or "")
        name = str(item.get("name") or "")
        itype = item.get("type")
        code = item_db.resolve_weapon_code(tid, name=name, item_type=itype)
        if not code:
            return ServiceResult.failure(
                "「%s」(tid=%s) 未在武器/皮肤目录中找到对应模型代码（仅武器与皮肤条目存在战斗模型）"
                % (name or "未命名", tid),
                code="NO_WEAPON_CODE",
            )
        models = data_svc.load_weapon_models()
        info = models.get(code)
        if not info:
            return ServiceResult.failure(
                "已识别模型代码「%s」，但本地模型索引中暂未收录该包（可先在外观页刷新皮肤/模型索引）" % code,
                code="MODEL_NOT_CACHED",
                data={"code": code},
            )
        assets = data_svc.load_weapon_assets()
        detail = assets.get(code) or {}
        if not detail and info.get("path") and pathlib.Path(info["path"]).is_file():
            try:
                detail = data_svc.scan_single_weapon_asset(info["path"])
            except Exception as exc:  # noqa: BLE001
                return ServiceResult.failure("解析模型包 %s 失败：%s" % (code, exc), code="SCAN_ERROR")
        lines = [
            "代码 %s · 模型包 %s（%.1f MB）"
            % (code, info.get("bundle", code), float(info.get("size") or 0) / 1048576.0)
        ]
        if detail.get("models"):
            lines.append("模型：" + "、".join(detail["models"]))
        if detail.get("animations"):
            lines.append("动画：" + "、".join(detail["animations"]))
        if detail.get("configs"):
            lines.append("配置/特效：" + "、".join(detail["configs"][:6]))
        if detail.get("types"):
            lines.append(
                "对象：" + "，".join("%s×%d" % kv for kv in list(detail["types"].items())[:6])
            )
        return ServiceResult.success(
            {"code": code, "info": info, "detail": detail, "summary_lines": lines},
            message="\n".join(lines),
        )

    def export_storage(
        self, items: dict[str, Any], out_dir: str | pathlib.Path | None = None
    ) -> ServiceResult:
        if not items:
            return ServiceResult.failure("还没有可导出的库存数据", code="EMPTY")
        folder = pathlib.Path(out_dir) if out_dir else pathlib.Path(os.path.expanduser("~"))
        path = folder / ("ssjj_storage_%s.json" % time.strftime("%Y%m%d_%H%M%S"))
        try:
            path.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
            return ServiceResult.success({"path": str(path)}, message="已导出 %s" % path)
        except OSError as exc:
            return ServiceResult.failure("导出失败：%s" % exc, code="IO_ERROR")


_INSTANCE: AdventureService | None = None
_INSTANCE_LOCK = threading.Lock()


def get_service() -> AdventureService:
    global _INSTANCE
    with _INSTANCE_LOCK:
        if _INSTANCE is None:
            _INSTANCE = AdventureService()
            lifecycle.register("adventure_bridge", on_stop=_INSTANCE.stop, order=20)
        return _INSTANCE
