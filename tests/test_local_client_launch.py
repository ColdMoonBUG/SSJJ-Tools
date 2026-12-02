"""Toolbox to local lobby startup handoff, without contacting the game server."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "toolbox"), str(ROOT)]

import backend


class LocalClientLaunchTests(unittest.TestCase):
    def test_toolbox_passes_fields_and_waits_for_login(self) -> None:
        spawned = {}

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
        self.assertIn("已登录 电信六区", message)
        self.assertIn("--login-stdin", spawned["cmd"])
        payload = json.loads(spawned["payload"].decode("utf-8"))
        self.assertEqual(payload, {"username": "demo", "password": "secret",
                                   "sid": 11, "serverName": "电信六区"})

    def test_missing_toolbox_credentials_does_not_open_login_form(self) -> None:
        with patch("quick_login.load_profile", return_value={}), patch(
            "backend.subprocess.Popen"
        ) as spawn:
            ok, message = backend.launch_local_client(
                "", "", "联通二区", with_skin_inject=False
            )
        self.assertFalse(ok)
        self.assertIn("填写账号和密码", message)
        spawn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
