"""An existing lobby cache can be reused across portable EXE versions."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "toolbox"))

import backend
import cache_location


class LobbyCacheLocationTest(unittest.TestCase):
    def test_existing_cache_and_new_downloads_use_selected_directory(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {"LOCALAPPDATA": directory}), \
             patch.object(backend, "accel_running", return_value=False), \
             patch.object(backend.P, "CACHE_DIR", "old"), \
             patch.object(backend.P, "MANIFEST_DIR", "old/config"), \
             patch.object(backend.C, "CACHE", "old"), \
             patch.object(backend.C, "DYN_DIR", "old/_dyn"), \
             patch.object(backend.EF, "CACHE", "old"):
            parent = Path(directory) / "previous-version"
            cache = parent / "lobby_res_cache"
            cache.mkdir(parents=True)
            old_file = cache / "Lobby_existing.swf"
            old_file.write_bytes(b"existing")
            ok, message = backend.lobby_set_cache_dir(str(parent))
            self.assertTrue(ok, message)
            self.assertEqual(Path(backend.lobby_cache_dir()), cache.resolve())
            self.assertEqual(Path(backend.C.CACHE), cache.resolve())
            self.assertEqual(Path(backend.EF.CACHE), cache.resolve())
            self.assertEqual(Path(cache_location.selected_dir("unused")), cache.resolve())
            self.assertEqual(old_file.read_bytes(), b"existing")

    def test_running_accelerator_defers_switch_without_changing_active_cache(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {"LOCALAPPDATA": directory}), \
             patch.object(backend, "accel_running", return_value=True), \
             patch.object(backend.P, "CACHE_DIR", "active"):
            selected = Path(directory) / "new-cache"
            ok, message = backend.lobby_set_cache_dir(str(selected))
            self.assertTrue(ok, message)
            self.assertIn("重新开启", message)
            self.assertEqual(backend.lobby_cache_dir(), "active")
            self.assertEqual(Path(backend.lobby_cache_selected_dir()), selected.resolve())

    def test_rejects_disk_root(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {"LOCALAPPDATA": directory}):
            root = str(Path(directory).anchor)
            ok, _message = cache_location.set_dir(root)
            self.assertFalse(ok)
            self.assertFalse(cache_location.config_path().exists())
