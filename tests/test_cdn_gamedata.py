# -*- coding: utf-8 -*-
"""单元测试与集成测试：4399 CDN res_config.xml + GameDataBin 实时皮肤数据拉取。"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import unittest
import zlib
from unittest import mock

_ROOT = pathlib.Path(__file__).resolve().parents[1]
for _p in (str(_ROOT), str(_ROOT / "toolbox"), str(_ROOT / "services" / "engine")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core import paths as core_paths
from protocol_client import amf3, skin_sync
from services.data import cdn_gamedata


def _make_encoded_gamedata(obj: dict, *, double_zlib: bool = True, encode: bool = True) -> bytes:
    enc = amf3.Encoder()
    enc.value(obj)
    blob = bytes(enc.out)
    if double_zlib:
        blob = zlib.compress(blob)
    blob = zlib.compress(blob)
    if encode:
        blob = cdn_gamedata.swf_encode(blob)
    return blob


SAMPLE_RES_CONFIG = b"""<?xml version="1.0" encoding="utf-8"?>
<root>
  <gameDataBin url="template/GameData_deadbeef1234.bin" md5="deadbeef1234" size="2048" compress="true" encode="true"/>
  <gameDataOtherBin url="template/GameDataOther_aaaa.bin" md5="aaaa" size="1024" compress="true" encode="true"/>
  <I18N url="config/I18N_bbbb.xml" md5="bbbb" size="512" compress="true" encode="true"/>
  <skinRes url="resources/skin_oath_sniper_vendetta.atf"/>
  <weaponSkin url="resources/skin_hammer_machinegun_sy.atf"/>
</root>
"""


SAMPLE_GAMEDATA = {
    "shop_weapon": {
        "16450": {"id": 16450, "codeName": "oath_sniper", "name": "誓言", "subType": 2},
        "16270": {"id": 16270, "codeName": "hammer_machinegun", "name": "破鸿", "subType": 4},
        "16271": {"id": 16271, "codeName": "hammer_machinegun", "name": "破鸿（乱斗）", "subType": 4},
        "16502": {"id": 16502, "codeName": "soul_pistol_legend2", "name": "镇魂•终焉", "subType": 6},
    },
    "shop_skin": {
        "2151": {
            "id": 2151,
            "skinType": 1,
            "codeName": "skin_oath_sniper_vendetta",
            "name": "血誓",
            "weaponId": "16450",
            "description": "血之誓言 该涂装适用于誓言",
        },
        "2150": {
            "id": 2150,
            "skinType": 1,
            "codeName": "skin_hammer_machinegun_sy",
            "name": "圣裁",
            "weaponId": "16270|16271",
            "description": "神圣裁决 该涂装适用于破鸿",
        },
        "9999": {
            "id": 9999,
            "skinType": 2,  # 角色/非武器皮肤，必须被过滤
            "codeName": "skin_char_ignore",
            "name": "非武器涂装",
            "weaponId": "16450",
            "description": "ignore",
        },
    },
}


class TestSwfDecodeAndParse(unittest.TestCase):
    def test_swf_decode_roundtrip_various_lengths(self):
        # 覆盖：空、短于 0x5B、刚好 0x5B、0x5B+1、整块、跨 6 块密钥循环 + 含尾块
        for size in (0, 10, 90, 91, 92, 1024, 1024 + 90, 1024 + 92, 6 * 1024 + 500, 7 * 1024 + 200):
            src = bytes((i * 37 + 13) % 256 for i in range(size))
            enc = cdn_gamedata.swf_encode(src)
            if size <= 91:
                self.assertEqual(enc, src)
            else:
                self.assertNotEqual(enc, src)
                # 仅偏移 0x5B 处改变
                self.assertEqual(enc[91] ^ src[91], ord("5"))  # key[5 - 0] == b'5'
            self.assertEqual(cdn_gamedata.swf_decode(enc), src)

    def test_parse_res_config(self):
        info = cdn_gamedata.parse_res_config(SAMPLE_RES_CONFIG, channel="s994")
        self.assertEqual(info["channel"], "s994")
        self.assertEqual(info["base_url"], "https://cdn.4399ssjj.com/s994/")
        gd = info["entries"]["gameDataBin"]
        self.assertEqual(gd["url"], "template/GameData_deadbeef1234.bin")
        self.assertEqual(gd["md5"], "deadbeef1234")
        self.assertTrue(gd["compress"])
        self.assertTrue(gd["encode"])
        self.assertEqual(info["skin_resources"], 2)

    def test_normalize_channel_fallback(self):
        self.assertEqual(cdn_gamedata.normalize_channel("s994"), "s994")
        self.assertEqual(cdn_gamedata.normalize_channel("S3"), "s3")
        self.assertEqual(cdn_gamedata.normalize_channel("unknown"), "s994")

    def test_decode_gamedata_bin_double_zlib_and_encoded(self):
        raw = _make_encoded_gamedata(SAMPLE_GAMEDATA, double_zlib=True, encode=True)
        decoded = cdn_gamedata.decode_gamedata_bin(raw, encoded=True, compressed=True)
        self.assertIn("shop_weapon", decoded)
        self.assertIn("shop_skin", decoded)
        self.assertEqual(decoded["shop_skin"]["2151"]["name"], "血誓")

    def test_build_catalog_from_gamedata_and_ct_t_inheritance(self):
        base = {
            "weapons": [
                {"code": "oath_sniper_ct", "name": "誓言·警", "id": 16450, "cat": "狙击枪", "subType": 2},
                {"code": "oath_sniper_t", "name": "誓言·匪", "id": 16450, "cat": "狙击枪", "subType": 2},
            ],
            "skins": [],
        }
        cat = cdn_gamedata.build_catalog_from_gamedata(SAMPLE_GAMEDATA, base_catalog=base)
        w_by_code = {w["code"]: w for w in cat["weapons"]}
        s_by_code = {s["code"]: s for s in cat["skins"]}

        self.assertIn("oath_sniper", w_by_code)
        self.assertIn("oath_sniper_ct", w_by_code)
        self.assertIn("oath_sniper_t", w_by_code)
        self.assertIn("soul_pistol_legend2", w_by_code)
        # 优先保留无括号基础名
        self.assertEqual(w_by_code["hammer_machinegun"]["name"], "破鸿")

        # 过滤非武器皮肤 skinType != 1
        self.assertNotIn("skin_char_ignore", s_by_code)
        self.assertIn("skin_oath_sniper_vendetta", s_by_code)
        self.assertEqual(s_by_code["skin_oath_sniper_vendetta"]["name"], "血誓")
        self.assertIn("oath_sniper_ct", s_by_code["skin_oath_sniper_vendetta"]["weapons"])
        self.assertIn("oath_sniper_t", s_by_code["skin_oath_sniper_vendetta"]["weapons"])
        self.assertEqual(s_by_code["skin_hammer_machinegun_sy"]["weapons"], ["hammer_machinegun"])


class TestCdnSyncIntegration(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_env = os.environ.get("SSJJ_TOOLBOX_DATA")
        os.environ["SSJJ_TOOLBOX_DATA"] = self._tmp.name
        core_paths.reset_cache()

    def tearDown(self):
        if self._old_env is None:
            os.environ.pop("SSJJ_TOOLBOX_DATA", None)
        else:
            os.environ["SSJJ_TOOLBOX_DATA"] = self._old_env
        core_paths.reset_cache()
        import skin_swap
        skin_swap.clear_catalog_cache()
        self._tmp.cleanup()

    def test_sync_from_cdn_writes_live_catalog_and_skips_same_md5(self):
        import skin_swap

        raw_bin = _make_encoded_gamedata(SAMPLE_GAMEDATA)

        def fake_get(url: str, timeout: float = 20.0) -> bytes:
            if url.endswith("res_config.xml"):
                return SAMPLE_RES_CONFIG
            if url.endswith("GameData_deadbeef1234.bin"):
                return raw_bin
            raise AssertionError("unexpected url: " + url)

        with mock.patch.object(cdn_gamedata, "_http_get", side_effect=fake_get):
            res = cdn_gamedata.sync_from_cdn(channel="s994", force=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["channel"], "s994")
            self.assertEqual(res["md5"], "deadbeef1234")
            self.assertEqual(res["skins"], 2)
            self.assertTrue(pathlib.Path(res["path"]).is_file())

            # core.paths 与 skin_swap 应立即命中最新 live catalog
            self.assertEqual(core_paths.weapon_catalog_path(), pathlib.Path(res["path"]))
            loaded = skin_swap.load_catalog(force=True)
            skin_codes = {s["code"] for s in loaded["skins"]}
            self.assertIn("skin_oath_sniper_vendetta", skin_codes)
            self.assertIn("skin_hammer_machinegun_sy", skin_codes)

            # 同 MD5 且 force=False 时直接跳过下载
            skipped = cdn_gamedata.sync_from_cdn(channel="s994", force=False, last_md5="deadbeef1234")
            self.assertTrue(skipped["ok"])
            self.assertEqual(skipped.get("skipped"), "unchanged")

    def test_skin_sync_channel_switch_and_auto_sync(self):
        self.assertEqual(skin_sync.get_channel(), "s994")
        self.assertEqual(skin_sync.set_channel("s3"), "s3")
        self.assertEqual(skin_sync.get_channel(), "s3")

        raw_bin = _make_encoded_gamedata(SAMPLE_GAMEDATA)

        def fake_get(url: str, timeout: float = 20.0) -> bytes:
            if url.endswith("res_config.xml"):
                return SAMPLE_RES_CONFIG
            return raw_bin

        with mock.patch.object(cdn_gamedata, "_http_get", side_effect=fake_get), \
             mock.patch.object(skin_sync, "refresh_from_bridge", return_value={}):
            res = skin_sync.auto_refresh(force=True, channel="s994")
            self.assertEqual(res["source"], "cdn:s994")
            self.assertEqual(res["channel"], "s994")
            self.assertEqual(res["skins"], 2)
            line = skin_sync.status_line()
            self.assertIn("s994", line)
            self.assertIn("皮肤 2", line)

    def test_bundled_catalog_has_latest_s994_skins(self):
        bundled = _ROOT / "weapon_catalog.json"
        data = json.loads(bundled.read_text(encoding="utf-8-sig"))
        skin_by_code = {s["code"]: s for s in data["skins"]}
        weapon_by_code = {w["code"]: w for w in data["weapons"]}
        self.assertIn("skin_oath_sniper_vendetta", skin_by_code)
        self.assertEqual(skin_by_code["skin_oath_sniper_vendetta"]["name"], "血誓")
        self.assertIn("oath_sniper", skin_by_code["skin_oath_sniper_vendetta"]["weapons"])
        self.assertIn("skin_hammer_machinegun_sy", skin_by_code)
        self.assertEqual(skin_by_code["skin_hammer_machinegun_sy"]["name"], "圣裁")
        self.assertIn("soul_pistol_legend2", weapon_by_code)
        self.assertIn("storm_eagle", weapon_by_code)


if __name__ == "__main__":
    unittest.main()
