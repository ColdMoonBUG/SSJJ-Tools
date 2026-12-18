r"""514 桥 AMF3 编解码门面：直接复用 protocol_client.amf3。"""

from __future__ import annotations

from protocol_client.amf3 import AmfError, Decoder, Encoder, decode_apc, encode_apc


def decode_any(data: bytes):
    return Decoder(data).value()


__all__ = ["AmfError", "Encoder", "Decoder", "encode_apc", "decode_apc", "decode_any"]
