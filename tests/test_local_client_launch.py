"""The retired local lobby must not launch from the toolbox."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "toolbox"), str(ROOT)]

import backend


class LocalClientLaunchTests(unittest.TestCase):
    def test_retired_entry_does_not_spawn_or_save_credentials(self) -> None:
        with patch("backend.subprocess.Popen") as spawn, patch(
            "quick_login.save_profile"
        ) as save:
            ok, message = backend.launch_local_client("demo", "secret", "联通二区")
        self.assertFalse(ok)
        self.assertIn("已停用", message)
        spawn.assert_not_called()
        save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
