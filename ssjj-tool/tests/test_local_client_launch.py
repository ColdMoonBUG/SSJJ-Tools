"""Toolbox to third-party local web lobby startup handoff tests."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "toolbox"), str(ROOT), str(ROOT / "services" / "engine")]

import backend


class LocalClientLaunchTests(unittest.TestCase):
    def test_toolbox_passes_fields_and_waits_for_login(self) -> None:
        spawned: dict = {}

        def fake_spawn(cmd, **kwargs):
            spawned["cmd"] = cmd
            spawned["process"] = MagicMock()
            spawned["process"].stdin.write.side_effect = lambda data: spawned.__setitem__("payload", data)
            spawned["process"].poll.return_value = None
            spawned["process"].pid = 12345
            status = Path(cmd[cmd.index("--status-file") + 1])
            status.write_text(json.dumps({"ok": True, "url": "http://127.0.0.1:63981/"}), encoding="utf-8")
            return spawned["process"]

        with tempfile.TemporaryDirectory() as folder, patch.object(
            backend, "DATA", Path(folder)
        ), patch("quick_login.load_profile", return_value={}), patch(
            "quick_login.save_profile", return_value=(True, "saved")
        ), patch("psutil.process_iter", return_value=[]), patch(
            "backend.subprocess.Popen", side_effect=fake_spawn
        ):
            ok, message = backend.launch_local_client(
                "demo", "secret", "电信六区", remember=False, with_skin_inject=False
            )
        self.assertTrue(ok, message)
        self.assertIn("电信六区", message)
        self.assertIn("--login-stdin", spawned["cmd"])
        payload = json.loads(spawned["payload"].decode("utf-8"))
        self.assertEqual(
            payload,
            {"username": "demo", "password": "secret", "sid": 11, "serverName": "电信六区"},
        )

    def test_empty_credentials_opens_web_lobby_for_manual_login(self) -> None:
        spawned: dict = {}

        def fake_spawn(cmd, **kwargs):
            spawned["cmd"] = cmd
            proc = MagicMock()
            proc.poll.return_value = None
            proc.pid = 23456
            status = Path(cmd[cmd.index("--status-file") + 1])
            status.write_text(json.dumps({"ok": True, "url": "http://127.0.0.1:63982/"}), encoding="utf-8")
            return proc

        with tempfile.TemporaryDirectory() as folder, patch.object(
            backend, "DATA", Path(folder)
        ), patch("quick_login.load_profile", return_value={}), patch(
            "quick_login.save_profile"
        ) as save, patch("psutil.process_iter", return_value=[]), patch(
            "backend.subprocess.Popen", side_effect=fake_spawn
        ):
            ok, message = backend.launch_local_client("", "", "联通二区", with_skin_inject=False)
        self.assertTrue(ok, message)
        self.assertNotIn("--login-stdin", spawned["cmd"])
        save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
