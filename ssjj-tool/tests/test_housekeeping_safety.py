"""Startup housekeeping must preserve an active official session and recent dumps."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "toolbox"), str(ROOT)]

import backend
import quick_login


class _MicroClient:
    info = {"pid": 4321, "name": "MicroClient.exe"}

    def terminate(self):
        raise AssertionError("Startup must not terminate MicroClient")

    def kill(self):
        raise AssertionError("Startup must not kill MicroClient")


class _RiskConfig:
    def load(self, reload=False):
        return {"inject": {"enabled": False}}


class _RiskGuard:
    def active_battle_dirs(self):
        return []


class _RiskProxy:
    def cleanup_stale(self, **kwargs):
        return {"bak": 0, "alt": 0, "dll": 0}


class HousekeepingSafetyTest(unittest.TestCase):
    def test_startup_preserves_official_process_and_recent_dump(self):
        with tempfile.TemporaryDirectory() as folder:
            dump_dir = Path(folder) / "ssjj-toolbox" / "hangdumps"
            dump_dir.mkdir(parents=True)
            recent = dump_dir / "recent.dmp"
            old = dump_dir / "old.dmp"
            recent.write_bytes(b"recent")
            old.write_bytes(b"old")
            timestamp = time.time() - 15 * 86400
            os.utime(old, (timestamp, timestamp))
            modules = {"config": _RiskConfig(), "guard": _RiskGuard(),
                       "proxy": _RiskProxy()}
            with patch.dict(os.environ, {"LOCALAPPDATA": folder}), \
                 patch.object(quick_login, "active_official_lobby", return_value=False), \
                 patch("psutil.process_iter", return_value=[_MicroClient()]), \
                 patch.object(backend, "_risk_mod", side_effect=modules.get):
                result = backend.startup_housekeeping()
            self.assertEqual(result["mc_killed"], 0)
            self.assertTrue(recent.exists())
            self.assertFalse(old.exists())


if __name__ == "__main__":
    unittest.main()
