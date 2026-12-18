r"""514 桥接线格式（wire format）。

外层帧（TCP, 双向）::

    [4]  method    ASCII，补齐/截断到 4 字节（send / recv / cdmg / stgm / stgl）
    [4]  ip        endpoint 的 IPv4
    [4]  port      int32 LE
    [4]  length    uint32 LE —— 后面 payload 的字节数
    [..] payload

内层帧（一个 RPC 帧）::

    [4]  size      uint32 BE —— 等于 body 长度 + 1
    [1]  flag      0 = 明文, 1 = zlib
    [..] body      AMF3 序列化的 common.net.APC
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

FLAG_PLAIN = 0
FLAG_ZLIB = 1

METHOD_SEND = "send"
METHOD_RECV = "recv"
METHOD_CMD = "cdmg"
METHOD_STG_SNAPSHOT = "stgm"
METHOD_STG_LIVE = "stgl"

KNOWN_METHODS = (
    METHOD_SEND,
    METHOD_RECV,
    METHOD_CMD,
    METHOD_STG_SNAPSHOT,
    METHOD_STG_LIVE,
)

MAX_PACK = 64 * 1024 * 1024


class WireError(ValueError):
    """帧不合法。"""


@dataclass(frozen=True)
class InnerFrame:
    flag: int
    body: bytes

    @property
    def compressed(self) -> bool:
        return self.flag == FLAG_ZLIB


@dataclass(frozen=True)
class OuterFrame:
    method: str
    ip: str
    port: int
    payload: bytes

    @property
    def endpoint(self) -> str:
        return "%s:%d" % (self.ip, self.port)

    def is_command(self) -> bool:
        return self.method == METHOD_CMD

    def command_text(self) -> str:
        if not self.is_command():
            raise WireError("不是 cdmg 帧")
        return self.payload.decode("utf-8", "replace")

    def inner(self) -> list[InnerFrame]:
        if self.is_command():
            raise WireError("cdmg 帧没有内层帧")
        return parse_inner_stream(self.payload)


def _ip_to_bytes(ip: str) -> bytes:
    parts = ip.split(".")
    if len(parts) != 4:
        raise WireError("IPv4 格式不对: %r" % ip)
    return bytes(int(p) & 0xFF for p in parts)


def build_inner(body: bytes, compress: bool = False) -> bytes:
    flag = FLAG_PLAIN
    payload = body
    if compress:
        payload = zlib.compress(body)
        flag = FLAG_ZLIB
    return struct.pack(">I", len(payload) + 1) + bytes((flag,)) + payload


def encode_inner(frame: InnerFrame) -> bytes:
    return struct.pack(">I", len(frame.body) + 1) + bytes((frame.flag,)) + frame.body


def build_outer(method: str, ip: str, port: int, payload: bytes) -> bytes:
    tag = method.encode("ascii")[:4].ljust(4, b"\0")
    return tag + _ip_to_bytes(ip) + struct.pack("<i", port) + struct.pack("<I", len(payload)) + payload


def build_command(text: str, ip: str = "0.0.0.0", port: int = 0) -> bytes:
    return build_outer(METHOD_CMD, ip, port, text.encode("utf-8"))


def build_call(
    function: str,
    parameters: list,
    ip: str,
    port: int,
    method: str = METHOD_SEND,
    compress: bool = False,
) -> bytes:
    from .amf3 import encode_apc

    body = encode_apc(function, parameters)
    return build_outer(method, ip, port, build_inner(body, compress))


class FrameAssembler:
    """跨 TCP 读的内层帧重组器。"""

    def __init__(self) -> None:
        self._buf = bytearray()

    def reset(self) -> None:
        self._buf.clear()

    @property
    def pending(self) -> int:
        return len(self._buf)

    def feed(self, data: bytes) -> list[InnerFrame]:
        if data:
            self._buf.extend(data)
        out: list[InnerFrame] = []
        while len(self._buf) >= 4:
            size = struct.unpack_from(">I", self._buf, 0)[0]
            if size == 0:
                raise WireError("内层帧 size=0")
            if size - 1 > MAX_PACK:
                raise WireError("包太大: %d > %d" % (size - 1, MAX_PACK))
            total = 4 + size
            if len(self._buf) < total:
                break
            flag = self._buf[4]
            body = bytes(self._buf[5:total])
            del self._buf[:total]
            if flag == FLAG_ZLIB:
                try:
                    body = zlib.decompress(body)
                except zlib.error as exc:
                    raise WireError("zlib 解压失败: %s" % exc) from exc
            elif flag != FLAG_PLAIN:
                raise WireError("未知内层 flag=%d" % flag)
            out.append(InnerFrame(flag, body))
        return out


def parse_inner_stream(payload: bytes) -> list[InnerFrame]:
    return FrameAssembler().feed(payload)


def parse_outer_header(header: bytes) -> tuple[str, str, int, int]:
    if len(header) != 16:
        raise WireError("外层头必须是 16 字节")
    method = header[:4].decode("ascii", "replace").rstrip("\0")
    ip = ".".join(str(b) for b in header[4:8])
    port, length = struct.unpack_from("<iI", header, 8)
    if length > MAX_PACK:
        raise WireError("外层 payload 过大: %d" % length)
    return method, ip, port, length
