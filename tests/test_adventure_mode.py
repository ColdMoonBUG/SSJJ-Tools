# -*- coding: utf-8 -*-
"""冒险模式端到端回环回归测试：
覆盖 514 桥保活、库存实时刷新、中文名称解析、5 项 RPC 线协议校验、离线快照、模型资产与 UI。
"""
from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from features.adventure import AdventureService
from services.bridge import amf3, inject as bridge_inject, item_db, wire
from services.bridge.battle import BattleBridge, userdata_to_items


class _MockDllClient:
    """模拟注入进 AirLobbyPreloader 的 aressoul.dll（TCP 客户端）。"""

    def __init__(self, port: int, storage_versions: list[dict] | None = None) -> None:
        self.port = port
        self.storage_versions = list(storage_versions or [])
        self._ver_idx = 0
        self.received_commands: list[str] = []
        self.received_calls: list[tuple[str, str, int, str, list]] = []
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def connect(self) -> None:
        self._sock = socket.create_connection(("127.0.0.1", self.port), timeout=2.0)
        self._sock.settimeout(0.2)
        # 模拟连接后先上报一条普通大厅 recv 帧以注册 lobby endpoint (2001)
        hello = wire.build_call("callbackHeartbeat", [1], "10.0.0.8", 2001, method=wire.METHOD_RECV)
        self._sock.sendall(hello)
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.5)

    def _recv_exact(self, n: int) -> bytes | None:
        assert self._sock is not None
        buf = bytearray()
        while len(buf) < n and not self._stop.is_set():
            try:
                chunk = self._sock.recv(n - len(buf))
            except socket.timeout:
                if buf:
                    continue
                return b""
            except OSError:
                return None
            if not chunk:
                return None
            buf.extend(chunk)
        return bytes(buf) if len(buf) == n else None

    def _loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            hdr = self._recv_exact(16)
            if hdr is None:
                break
            if hdr == b"":
                continue
            method, ip, port, length = wire.parse_outer_header(hdr)
            payload = b"" if length == 0 else self._recv_exact(length)
            if payload is None:
                break
            if method == wire.METHOD_CMD:
                cmd = payload.decode("utf-8", "replace")
                self.received_commands.append(cmd)
                if cmd in ("GetStorageMapLive", "GetStorageMap") and self.storage_versions:
                    ud = self.storage_versions[min(self._ver_idx, len(self.storage_versions) - 1)]
                    self._ver_idx += 1
                    resp_method = wire.METHOD_STG_LIVE if cmd == "GetStorageMapLive" else wire.METHOD_STG_SNAPSHOT
                    frame = wire.build_call(
                        "callBackGetUserDataByLogin",
                        [ud],
                        "10.0.0.8",
                        2001,
                        method=resp_method,
                        compress=True,
                    )
                    self._sock.sendall(frame)
            else:
                for inner in wire.parse_inner_stream(payload):
                    apc = amf3.decode_apc(inner.body)
                    self.received_calls.append(
                        (method, ip, port, apc["functionName"], list(apc["parameters"]))
                    )


class AdventureModeRegressionTest(unittest.TestCase):
    def test_module_loaded_matches_hashed_and_plain_aressoul_dll(self):
        self.assertTrue(bridge_inject.is_bridge_module_name("aressoul.dll"))
        self.assertTrue(bridge_inject.is_bridge_module_name("aressoul_022df434.dll"))
        self.assertTrue(bridge_inject.is_bridge_module_name("ARESSOUL_NEW.DLL"))
        self.assertFalse(bridge_inject.is_bridge_module_name("kernel32.dll"))

    def test_item_db_resolves_chinese_names_by_type(self):
        self.assertEqual(item_db.resolve_name("1", item_type=1), "M4A1")
        self.assertEqual(item_db.resolve_name("1024", item_type=8), "火凤凰")
        self.assertIn("雷霆冲击", item_db.resolve_name("10155", item_type=6))
        self.assertTrue(item_db.resolve_name("120061952", item_type=4))

    def test_bridge_survives_idle_timeout_and_executes_full_workflow(self):
        v1 = {
            "playerName": "测试指挥官",
            "storageMap": {
                "1001": {"id": 1001, "tid": 1, "type": 1, "amount": 1, "equipedBag": (2 << 16) | 1},
                "2001": {"id": 2001, "tid": 120061952, "type": 4, "amount": 5, "equipedBag": 0},
                "3001": {"id": 3001, "tid": 10155, "type": 6, "amount": 1, "equipedBag": 0},
                "3002": {"id": 3002, "tid": 10255, "type": 6, "amount": 1, "equipedBag": 0},
                "3003": {"id": 3003, "tid": 10355, "type": 6, "amount": 1, "equipedBag": 0},
            },
        }
        v2 = {
            "playerName": "测试指挥官",
            "storageMap": {
                **v1["storageMap"],
                "4001": {"id": 4001, "tid": 1024, "type": 8, "amount": 1, "equipedBag": 0},
            },
        }

        svc = AdventureService(port=0, host="127.0.0.1")
        started = svc.ensure_started()
        self.assertTrue(started.ok, started.summary)
        port = started.data["port"]
        client = _MockDllClient(port, storage_versions=[v1, v2])
        try:
            client.connect()
            self.assertTrue(svc.bridge.server.wait_connected(timeout=2.0))

            # 关键回归断言：空闲超过 1.2s（原 0.5s 超时会强踢连接）仍保持在线！
            time.sleep(1.25)
            self.assertEqual(svc.bridge.connected, 1, "514 桥在空闲超时后意外断开了 DLL 连接")

            # status() 不应与自身监听端口冲突
            st = svc.get_status()
            self.assertTrue(st.ok)
            self.assertTrue(st.data["listening"])
            self.assertEqual(st.data["connected"], 1)

            # 首次实时库存抓取 + 中文名称自动补全 + 装备位解析
            snap1 = svc.load_storage(live=True, timeout=5.0)
            self.assertTrue(snap1.ok, snap1.summary)
            items1 = snap1.data["items"]
            self.assertEqual(len(items1), 5)
            self.assertEqual(items1["1"]["name"], "M4A1")
            self.assertEqual(items1["1"]["equip_pvp"], 1)
            self.assertEqual(items1["1"]["equip_rpg"], 2)
            self.assertIn("雷霆冲击", items1["10155"]["name"])

            # 第二次刷新必须拿到新版本（不能返回旧缓存）
            snap2 = svc.load_storage(live=True, timeout=5.0)
            self.assertTrue(snap2.ok, snap2.summary)
            self.assertEqual(len(snap2.data["items"]), 6)
            self.assertEqual(snap2.data["items"]["1024"]["name"], "火凤凰")

            # 校验全部 5 项冒险 RPC 的精确线协议参数
            r_eq = svc.equip_items([items1["1"]], bag_id=2)
            self.assertTrue(r_eq.ok, r_eq.summary)
            r_bt = svc.enter_battle(equip_slot=3)
            self.assertTrue(r_bt.ok, r_bt.summary)
            r_pk = svc.open_packs([items1["120061952"]], open_all=True)
            self.assertTrue(r_pk.ok, r_pk.summary)
            r_dc = svc.decompose_chips([items1["10155"]])
            self.assertTrue(r_dc.ok, r_dc.summary)
            # 少于 3 枚芯片应明确报错
            r_rs_fail = svc.restructure_chips([items1["10155"], items1["10255"]])
            self.assertFalse(r_rs_fail.ok)
            r_rs_ok = svc.restructure_chips([items1["10155"], items1["10255"], items1["10355"]])
            self.assertTrue(r_rs_ok.ok, r_rs_ok.summary)

            # 等客户端收齐全部 5 条 RPC
            deadline = time.monotonic() + 2.0
            while len(client.received_calls) < 5 and time.monotonic() < deadline:
                time.sleep(0.05)
            calls = [(fn, params) for _m, _ip, _p, fn, params in client.received_calls]
            self.assertEqual(
                calls,
                [
                    ("dragoonEquip", [2, "1001"]),
                    ("dragoonIntoBattle", [3]),
                    ("useStoragePack", ["2001", 5]),
                    ("getDragoonChipDecompose", [["3001"], False]),
                    ("getDragoonChipRestructure", [["3001", "3002", "3003"]]),
                ],
            )
        finally:
            client.close()
            svc.stop()

    def test_offline_snapshot_and_weapon_asset_inspection(self):
        svc = AdventureService(port=0)
        with tempfile.TemporaryDirectory() as td:
            json_path = Path(td) / "mp_userdata.json"
            json_path.write_text(
                json.dumps(
                    {
                        "playerName": "离线角色",
                        "storageMap": {
                            "9001": {"id": 9001, "tid": 1, "type": 1, "amount": 1, "equipedBag": 0}
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            res = svc.load_offline_snapshot(json_path)
            self.assertTrue(res.ok, res.summary)
            self.assertEqual(res.data["items"]["1"]["name"], "M4A1")

            # 模型资产查询应正确按名称/tid 映射到武器 code（不再错拿 tid 去搜 md5）
            with patch("services.data.load_weapon_models", return_value={
                "m4a1": {"bundle": "m4a1_deadbeef", "size": 2 * 1048576, "path": ""}
            }), patch("services.data.load_weapon_assets", return_value={
                "m4a1": {"models": ["gun.wmdl"], "animations": ["gun.anm"], "configs": ["ui_layout"]}
            }):
                ar = svc.inspect_weapon_assets({"tid": "1", "name": "M4A1", "type": 1})
                self.assertTrue(ar.ok, ar.summary)
                self.assertEqual(ar.data["code"], "m4a1")
                self.assertIn("gun.wmdl", ar.message)

    def test_adventure_page_ui_renders_and_filters_items(self):
        from PySide6.QtWidgets import QApplication
        from core import ServiceResult
        from ui.pages.adventure import AdventurePage

        app = QApplication.instance() or QApplication([])

        class _DummyApp:
            def __init__(self):
                self.toasts = []

            def notify(self, msg):
                self.toasts.append(msg)

            def run(self, fn, on_done=None, quiet=False):
                res = fn(None)
                if on_done:
                    on_done(res)

        dummy = _DummyApp()
        page = AdventurePage(dummy)
        items = userdata_to_items(
            {
                "storageMap": {
                    "1001": {"id": 1001, "tid": 1, "type": 1, "amount": 1, "equipedBag": 1},
                    "2001": {"id": 2001, "tid": 1024, "type": 8, "amount": 1, "equipedBag": 0},
                }
            }
        )
        page._apply_storage_result(ServiceResult.success({"items": items}, message="已载入 2 件"))
        self.assertEqual(page.tbl.rowCount(), 2)
        page.ed_search.setText("M4A1")
        self.assertEqual(page.tbl.rowCount(), 1)
        self.assertEqual(page.tbl.item(0, 0).text(), "M4A1")
        self.assertEqual(page.tbl.item(0, 4).text(), "PVP:1")

        # 失败结果必须明确显示错误信息，不能静默吞掉
        page._apply_storage_result(ServiceResult.failure("未连接微端"))
        self.assertIn("未连接微端", page.lb_storage_msg.text())
        page.deleteLater()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
