"""Small, dependency-free codecs for the launch token and battle TCP envelope.

The field numbering comes from the current client and the captured handshake
documented in D:/code/sjsf/_work/进图初始化协议.md. This module does not log secrets.
"""

from __future__ import annotations

from dataclasses import dataclass
import struct


ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
MAX_FRAME = 4 * 1024 * 1024


class ProtocolError(ValueError):
    pass


def base62_decode(value: str) -> bytes:
    """Decode the game's escaped six-bit alphabet (9A/9B/9C = 61/62/63)."""
    if value.endswith("/"):
        value = value[:-1]
    codes = []
    index = 0
    while index < len(value):
        char = value[index]
        if char == "9":
            index += 1
            if index == len(value) or value[index] not in "ABC":
                raise ProtocolError("invalid Base62 escape")
            codes.append(61 + "ABC".index(value[index]))
        else:
            code = ALPHABET.find(char)
            if code < 0 or code >= 61:
                raise ProtocolError("invalid Base62 character")
            codes.append(code)
        index += 1
    if len(codes) % 4 == 1:
        raise ProtocolError("incomplete Base62 group")
    result = bytearray()
    for pos in range(0, len(codes), 4):
        group = codes[pos:pos + 4]
        if len(group) >= 2:
            result.append((group[0] << 2) | (group[1] >> 4))
        if len(group) >= 3:
            result.append(((group[1] & 15) << 4) | (group[2] >> 2))
        if len(group) == 4:
            result.append(((group[2] & 3) << 6) | group[3])
    return bytes(result)


def base62_encode(data: bytes) -> str:
    """Mirror Base62Utility.base62Encode for fixture round trips."""
    chars = []
    for pos in range(0, len(data), 3):
        chunk = data[pos:pos + 3]
        codes = [chunk[0] >> 2]
        codes.append(((chunk[0] & 3) << 4) | (chunk[1] >> 4 if len(chunk) > 1 else 0))
        if len(chunk) > 1:
            codes.append(((chunk[1] & 15) << 2) | (chunk[2] >> 6 if len(chunk) > 2 else 0))
        if len(chunk) > 2:
            codes.append(chunk[2] & 63)
        for code in codes:
            chars.append(ALPHABET[code] if code < 61 else "9" + "ABC"[code - 61])
    return "".join(chars)


def encode_varint(value: int) -> bytes:
    if value < 0:
        value &= (1 << 64) - 1
    out = bytearray()
    while value >= 128:
        out.append((value & 127) | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def decode_varint(data: bytes, offset: int = 0) -> tuple[int, int]:
    value = 0
    for index in range(10):
        if offset >= len(data):
            raise ProtocolError("truncated varint")
        byte = data[offset]
        offset += 1
        value |= (byte & 127) << (7 * index)
        if byte < 128:
            return value, offset
    raise ProtocolError("oversized varint")


@dataclass(frozen=True)
class Field:
    number: int
    wire_type: int
    value: int | bytes


def decode_fields(data: bytes) -> list[Field]:
    if len(data) > MAX_FRAME:
        raise ProtocolError("message exceeds limit")
    fields = []
    offset = 0
    while offset < len(data):
        tag, offset = decode_varint(data, offset)
        number, wire_type = tag >> 3, tag & 7
        if number == 0:
            raise ProtocolError("invalid field number")
        if wire_type == 0:
            value, offset = decode_varint(data, offset)
        elif wire_type == 1:
            if offset + 8 > len(data):
                raise ProtocolError("truncated fixed64")
            value = data[offset:offset + 8]
            offset += 8
        elif wire_type == 2:
            length, offset = decode_varint(data, offset)
            if length > MAX_FRAME or offset + length > len(data):
                raise ProtocolError("truncated length-delimited field")
            value = data[offset:offset + length]
            offset += length
        elif wire_type == 5:
            if offset + 4 > len(data):
                raise ProtocolError("truncated fixed32")
            value = data[offset:offset + 4]
            offset += 4
        else:
            raise ProtocolError(f"unsupported protobuf wire type {wire_type}")
        fields.append(Field(number, wire_type, value))
    return fields


def field_varint(number: int, value: int) -> bytes:
    return encode_varint(number << 3) + encode_varint(value)


def field_bytes(number: int, value: bytes | str) -> bytes:
    if isinstance(value, str):
        value = value.encode("utf-8")
    return encode_varint((number << 3) | 2) + encode_varint(len(value)) + value


def battle_login_data(room_id: int, user_id: int, timestamp: str,
                      sign: str, login_type: int = 1, np_gray: bool = False,
                      scene_host: str = "", scene_port: int = 0,
                      additional_json: str = "") -> bytes:
    """Encode the fields used by ConnectToServerUtility / FakeGameNetworkStack."""
    if room_id <= 0 or user_id <= 0 or not timestamp or not sign:
        raise ProtocolError("incomplete battle ticket")
    out = bytearray()
    out += field_varint(1, room_id)
    out += field_varint(2, user_id)
    out += field_bytes(3, timestamp)
    out += field_bytes(4, sign)
    if scene_host:
        out += field_bytes(100, scene_host)
    if scene_port > 0:
        out += field_varint(101, scene_port)
    out += field_varint(200, login_type)
    if additional_json:
        out += field_bytes(201, additional_json)
    if np_gray:
        out += field_varint(202, 1)
    return bytes(out)


def battle_apc(method_id: int, content: bytes = b"") -> bytes:
    body = field_varint(1, method_id)
    if content:
        body += field_bytes(2, content)
    return struct.pack(">I", len(body)) + body


def parse_battle_frame(frame: bytes) -> tuple[int, bytes]:
    if len(frame) < 4:
        raise ProtocolError("short TCP frame")
    length = struct.unpack(">I", frame[:4])[0]
    if length > MAX_FRAME or length != len(frame) - 4:
        raise ProtocolError("invalid TCP frame length")
    fields = decode_fields(frame[4:])
    method = next((field.value for field in fields if field.number == 1 and field.wire_type == 0), None)
    content = next((field.value for field in fields if field.number == 2 and field.wire_type == 2), b"")
    if not isinstance(method, int) or not isinstance(content, bytes):
        raise ProtocolError("invalid APC envelope")
    return method, content
