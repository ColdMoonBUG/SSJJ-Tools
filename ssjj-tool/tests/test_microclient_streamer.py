"""The native MicroClient caption is masked without changing login data."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from risk import microclient_streamer


ORIGINAL = b'''<?xml version="1.0" encoding="UTF-8"?>
<Window><HorizontalLayout name="titleRegion">
<Label name="lblUserName" width="180" height="18" padding="10,9,0,0" text=""/>
</HorizontalLayout><CefWebkit name="cef"/></Window>'''


def fixture(root):
    micro = root / "MicroClient64"
    layout = micro / "skin" / "zh-CN" / "GameBoxFrame.xml"
    layout.parent.mkdir(parents=True)
    layout.write_bytes(ORIGINAL)
    (micro / "patch_version.conf").write_text("1.0.1.477\n", encoding="ascii")
    manifest = micro / "md5cache" / "1.0.1.477.md5.list"
    manifest.parent.mkdir()
    manifest.write_bytes(b"skin\\zh-CN\\GameBoxFrame.xml," + hashlib.md5(ORIGINAL).hexdigest().encode() + b"\r\n")
    digest = Path(str(manifest) + ".md5")
    digest.write_bytes(hashlib.md5(manifest.read_bytes()).hexdigest().encode())
    return layout, manifest, digest


class MicroClientStreamerTest(unittest.TestCase):
    def test_install_update_and_restore_original_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            layout, manifest, digest = fixture(root)
            original_manifest, original_digest = manifest.read_bytes(), digest.read_bytes()
            record = root / "streamer.json"
            self.assertTrue(microclient_streamer.install(root, record, '隐私"号', "电信一区"))
            first = layout.read_text(encoding="utf-8")
            self.assertIn('name="lblUserName"', first)
            self.assertIn('visible="false"', first)
            self.assertIn('width="0"', first)
            self.assertIn('隐私&quot;号  电信一区', first)
            self.assertIn(hashlib.md5(layout.read_bytes()).hexdigest().encode(), manifest.read_bytes())
            self.assertEqual(digest.read_bytes(), hashlib.md5(manifest.read_bytes()).hexdigest().encode())
            self.assertFalse(microclient_streamer.install(root, record, '隐私"号', "电信一区"))
            self.assertTrue(microclient_streamer.install(root, record, "新昵称", "联1"))
            self.assertIn("新昵称  联通一区", layout.read_text(encoding="utf-8"))
            self.assertTrue(microclient_streamer.restore(root, record))
            self.assertEqual(layout.read_bytes(), ORIGINAL)
            self.assertEqual(manifest.read_bytes(), original_manifest)
            self.assertEqual(digest.read_bytes(), original_digest)
            self.assertFalse(record.exists())

    def test_external_update_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            layout, manifest, digest = fixture(root)
            record = root / "streamer.json"
            microclient_streamer.install(root, record, "别名", "双线一区")
            layout.write_bytes(b"updated by launcher")
            with self.assertRaises(ValueError):
                microclient_streamer.restore(root, record)
            self.assertEqual(layout.read_bytes(), b"updated by launcher")

    def test_external_manifest_update_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            layout, manifest, digest = fixture(root)
            record = root / "streamer.json"
            microclient_streamer.install(root, record, "别名", "双线一区")
            patched_layout = layout.read_bytes()
            manifest.write_bytes(b"new official version")
            with self.assertRaises(ValueError):
                microclient_streamer.restore(root, record)
            self.assertEqual(layout.read_bytes(), patched_layout)
            self.assertEqual(manifest.read_bytes(), b"new official version")

    def test_upgrades_old_record_without_losing_original_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            layout, manifest, digest = fixture(root)
            original_manifest = manifest.read_bytes()
            record = root / "streamer.json"
            old_variant = microclient_streamer._variant(ORIGINAL, "旧昵称", "联通一区")
            layout.write_bytes(old_variant)
            record.write_text(json.dumps({
                "target": str(layout.resolve()),
                "original": __import__("base64").b64encode(ORIGINAL).decode(),
                "original_sha256": hashlib.sha256(ORIGINAL).hexdigest(),
                "applied_sha256": hashlib.sha256(old_variant).hexdigest(),
            }), encoding="utf-8")
            self.assertTrue(microclient_streamer.install(root, record, "新昵称", "电信六区"))
            self.assertIn("新昵称  电信六区", layout.read_text(encoding="utf-8"))
            self.assertNotEqual(manifest.read_bytes(), original_manifest)
            self.assertTrue(microclient_streamer.restore(root, record))
            self.assertEqual(layout.read_bytes(), ORIGINAL)
            self.assertEqual(manifest.read_bytes(), original_manifest)

    def test_recovers_manifest_when_old_running_toolbox_rewrites_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            layout, manifest, digest = fixture(root)
            original_manifest = manifest.read_bytes()
            old_variant = microclient_streamer._variant(ORIGINAL, "旧昵称", "联通一区")
            layout.write_bytes(old_variant)
            record = root / "streamer.json"
            record.write_text(json.dumps({
                "target": str(layout.resolve()),
                "original": __import__("base64").b64encode(ORIGINAL).decode(),
                "original_sha256": hashlib.sha256(ORIGINAL).hexdigest(),
                "applied_sha256": hashlib.sha256(old_variant).hexdigest(),
            }), encoding="utf-8")
            patched_manifest = microclient_streamer._manifest_variant(
                original_manifest, ORIGINAL,
                microclient_streamer._variant(ORIGINAL, "更早昵称", "双线一区"))
            manifest.write_bytes(patched_manifest)
            digest.write_bytes(hashlib.md5(patched_manifest).hexdigest().encode())
            self.assertTrue(microclient_streamer.install(root, record, "新昵称", "电信六区"))
            self.assertIn(hashlib.md5(layout.read_bytes()).hexdigest().encode(), manifest.read_bytes())
            self.assertTrue(microclient_streamer.restore(root, record))
            self.assertEqual(layout.read_bytes(), ORIGINAL)
            self.assertEqual(manifest.read_bytes(), original_manifest)


if __name__ == "__main__":
    unittest.main()
