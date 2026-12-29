import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "toolbox"), str(ROOT)]

import lanzou_update
import updater


class LanzouUpdateTest(unittest.TestCase):
    def test_password_folder_listing_uses_file_names_and_skips_subfolders(self):
        page = ("filemoreajax.php?file=42 't': folderToken 'k': folderKey "
                "var folderToken = 'token'; var folderKey = 'key'; "
                "'uid': '7', 'puid': '', 'lx': 2")
        listing = json.dumps({"zt": 1, "text": [
            {"id": "subfolder", "name_all": "old", "t": "1"},
            {"id": "abc", "name_all": "SSJJ-Toolbox-1.2.7.exe", "size": "63.6 M", "t": "0"},
        ]})
        with patch.object(lanzou_update, "_read", side_effect=[page, listing]) as read:
            files = lanzou_update.list_folder()
        self.assertEqual([file["name"] for file in files], ["SSJJ-Toolbox-1.2.7.exe"])
        self.assertEqual(files[0]["url"], "https://lyhc.lanzouc.com/abc")
        self.assertEqual(read.call_args_list[1].args[2]["pwd"], "")

    def test_file_page_resolves_direct_link_on_demand(self):
        page = '<iframe src="/fn?abc"></iframe>'
        frame = ("var wp_sign = 'sign'; var ajaxdata = 'key'; "
                 "url: '/ajaxfiles.php?file=42'; 'websign': '2'")
        result = json.dumps({"zt": 1, "dom": "https://developer4.lanrar.com",
                             "url": "token"})
        with patch.object(lanzou_update, "_read", side_effect=[page, frame, result]), \
             patch.object(lanzou_update, "_final_redirect", return_value=""):
            url = lanzou_update.resolve_file_url("https://lyhc.lanzouc.com/abc")
        self.assertEqual(url, "https://developer4.lanrar.com/file/token")

    def test_newest_version_is_selected_from_folder(self):
        entries = [
            {"name": "SSJJ-Toolbox-1.2.6.exe", "url": "https://lyhc.lanzouc.com/old", "size": "63.6 M"},
            {"name": "SSJJ-Toolbox-1.2.8.exe", "url": "https://lyhc.lanzouc.com/new", "size": "64 M"},
            {"name": "notes.zip", "url": "https://lyhc.lanzouc.com/zip", "size": "1 K"},
        ]
        with patch.object(lanzou_update, "list_folder", return_value=entries), \
             patch.object(updater, "APP_VERSION", "1.2.7"):
            info = updater.check_update_lanzou()
        self.assertTrue(info["ok"])
        self.assertTrue(info["has_update"])
        self.assertEqual(info["latest"], "1.2.8")
        self.assertEqual(info["file_share_url"], "https://lyhc.lanzouc.com/new")

    def test_open_refreshes_latest_file_and_falls_back_to_share_page(self):
        old = {"file_share_url": "https://lyhc.lanzouc.com/old"}
        fresh = {"file_share_url": "https://lyhc.lanzouc.com/new"}
        with patch.object(updater, "check_update_lanzou", return_value=fresh), \
             patch.object(lanzou_update, "resolve_file_url", return_value="https://dl.example/file") as resolve:
            url, _message = updater.update_open_url(old)
        self.assertEqual(url, "https://dl.example/file")
        resolve.assert_called_once_with(fresh["file_share_url"])
        with patch.object(updater, "check_update_lanzou", return_value=fresh), \
             patch.object(lanzou_update, "resolve_file_url", side_effect=lanzou_update.LanzouError("offline")):
            url, _message = updater.update_open_url(old)
        self.assertEqual(url, fresh["file_share_url"])

    def test_check_update_prefers_lanzou_and_falls_back_to_github(self):
        lz_ok = {"ok": True, "source": "lanzou", "latest": "2.5.0"}
        gh_ok = {"ok": True, "source": "api", "latest": "2.4.0"}
        with patch.object(updater, "check_update_lanzou", return_value=lz_ok) as lz, \
             patch.object(updater, "check_update_github", return_value=gh_ok) as gh:
            res = updater.check_update()
        self.assertEqual(res["source"], "lanzou")
        lz.assert_called_once()
        gh.assert_not_called()

        lz_fail = {"ok": False, "source": "lanzou", "error": "timeout"}
        with patch.object(updater, "check_update_lanzou", return_value=lz_fail), \
             patch.object(updater, "check_update_github", return_value=gh_ok) as gh:
            res = updater.check_update()
        self.assertEqual(res["source"], "api")
        gh.assert_called_once()

    def test_download_update_lanzou_resolves_direct_url_and_skips_exact_size(self):
        import tempfile

        def fake_curl(url, tmp_path, mirror_name, **kwargs):
            self.assertEqual(url, "https://dl.lanrar.com/file/direct-token")
            self.assertEqual(kwargs.get("referer"), "https://lyhc.lanzouc.com/new")
            self.assertEqual(mirror_name, "蓝奏云高速直链")
            tmp_path.write_bytes(b"MZ" + b"\x00" * (1024 * 1024 + 16))

        with tempfile.TemporaryDirectory() as td, \
             patch.object(updater, "_writable_target_dir", return_value=Path(td)), \
             patch.object(lanzou_update, "resolve_file_url", return_value="https://dl.lanrar.com/file/direct-token") as resolve, \
             patch.object(updater, "_download_via_curl", side_effect=fake_curl), \
             patch.object(updater, "probe_mirrors") as probe:
            ok, msg, saved, _script = updater.download_update(
                "https://lyhc.lanzouc.com/new",
                "SSJJ-Toolbox-2.5.0.exe",
                expected_size=60 * 1024 * 1024,  # 蓝奏云人类可读大小不精确，不应拦截
                source="lanzou",
            )
            self.assertTrue(ok, msg)
            self.assertTrue(Path(saved).is_file())
            resolve.assert_called_once_with("https://lyhc.lanzouc.com/new")
            probe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
