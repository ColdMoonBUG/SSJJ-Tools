"""Protocol compatibility checks without account credentials or network access."""

from __future__ import annotations

import unittest

from protocol_client.amf3 import decode_apc, encode_apc
from protocol_client.codec import (base62_decode, base62_encode, battle_apc,
                                   battle_login_data, decode_fields, parse_battle_frame)
from protocol_client.lobby_probe import flashvars_from_page


class ProtocolClientTests(unittest.TestCase):
    def test_base62_escaped_roundtrip(self) -> None:
        for raw in (b"\x00", b"\xff\xff\xff", bytes(range(256))):
            self.assertEqual(base62_decode(base62_encode(raw)), raw)
        self.assertEqual(base62_encode(b"\xff\xff\xff"), "9C9C9C9C")

    def test_battle_frame_matches_recorded_wire_sample(self) -> None:
        frame = bytes.fromhex(
            "00000018 0842 1214 0837 1033 18d00f 20d00f 505a 581e 600a 683a 703c")
        method, content = parse_battle_frame(frame)
        self.assertEqual(method, 66)
        self.assertEqual([(f.number, f.value) for f in decode_fields(content)][:2],
                         [(1, 55), (2, 51)])

    def test_battle_login_tag_numbers(self) -> None:
        login = battle_login_data(1001, 2002, "123456", "signed")
        self.assertEqual([f.number for f in decode_fields(login)],
                         [1, 2, 3, 4, 200, 202])
        outer = battle_apc(2, login)
        self.assertEqual(parse_battle_frame(outer), (2, login))

    def test_lobby_apc_and_duplicate_flashvars(self) -> None:
        payload = encode_apc("loginV3", ["hero", 1, "123", "sign", 1,
                                         {"clientIp": ""}, ""])
        decoded = decode_apc(payload)
        self.assertEqual(decoded["$class"], "common.net.APC")
        self.assertEqual(decoded["functionName"], "loginV3")
        self.assertEqual(decoded["parameters"][5], {"clientIp": ""})
        page = (b"flashvars.extParams='%7B%22clientIp%22%3A%22%22%7D';"
                b"flashvars.extParams='{\\\"clientIp\\\":\\\"\\\"}';"
                b"flashvars.username='hero';flashvars.timestamp='123';"
                b"flashvars.sign='sign';flashvars.isadult='1';"
                b"flashvars.resurl='https://example.com/s5/';")
        vars = flashvars_from_page(page)
        self.assertEqual(vars["extParams"], "%7B%22clientIp%22%3A%22%22%7D")


if __name__ == "__main__":
    unittest.main()
