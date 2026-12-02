"""Exercise the official lobby login handshake with a local captured ticket.

Run login_probe.py --capture-response first. The captured page and raw responses
remain in gitignored captures/. Nothing from the account ticket is printed.
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import re
import socket
import struct
from urllib.parse import unquote, urljoin
from urllib.request import urlopen
import xml.etree.ElementTree as ET
import zlib

from .amf3 import AmfError, decode_apc, encode_apc


CAPTURES = Path(__file__).parent / "captures"
MAX_FRAME = 4 * 1024 * 1024


def flashvars_from_page(page: bytes) -> dict[str, str]:
    text = page.decode("utf-8", "replace")
    matches = re.findall(r"flashvars\.([A-Za-z0-9_]+)\s*=\s*([\"'])(.*?)\2\s*;",
                         text, re.DOTALL)
    result = {}
    for key, _, value in matches:
        result.setdefault(key, html.unescape(value))
    required = ("username", "timestamp", "sign", "isadult", "extParams", "resurl")
    if any(not result.get(key) for key in required):
        raise ValueError("captured lobby page is missing login fields")
    return result


def endpoints(resurl: str) -> list[tuple[str, int]]:
    config_url = urljoin(resurl, "config/hall_config.xml")
    with urlopen(config_url, timeout=15) as response:
        content = response.read(256 * 1024)
    CAPTURES.mkdir(exist_ok=True)
    (CAPTURES / "hall_config.xml").write_bytes(content)
    root = ET.fromstring(content)
    servers = root.findtext("servers") or ""
    result = []
    for server in servers.split("|"):
        host, sep, port = server.rpartition(":")
        if sep and port.isdigit() and 0 < int(port) < 65536:
            result.append((host, int(port)))
    if not result:
        raise ValueError("hall config contains no TCP endpoints")
    return result


def read_exact(conn: socket.socket, size: int) -> bytes:
    parts = bytearray()
    while len(parts) < size:
        chunk = conn.recv(size - len(parts))
        if not chunk:
            raise ConnectionError("lobby closed the TCP connection")
        parts.extend(chunk)
    return bytes(parts)


def read_packet(conn: socket.socket) -> bytes:
    length = struct.unpack(">I", read_exact(conn, 4))[0]
    if length < 2 or length > MAX_FRAME:
        raise ValueError("invalid lobby frame size")
    packet = read_exact(conn, length)
    if packet[0] == 1:
        return zlib.decompress(packet[1:])
    if packet[0] != 0:
        raise ValueError("invalid lobby compression flag")
    return packet[1:]


def safe_summary(apc: dict) -> str:
    name = apc.get("functionName", "?")
    params = apc.get("parameters", [])
    if not isinstance(params, list):
        return f"{name}: non-array parameters"
    if name == "callbackGetUserCharacterState" and params and isinstance(params[0], bool):
        return f"{name}: {params[0]}"
    if name == "callBackLoginV3" and params and isinstance(params[0], int):
        return f"{name}: status={params[0]}"
    shapes = []
    for item in params:
        if isinstance(item, dict):
            shapes.append("object{" + ",".join(sorted(item)[:12]) + "}")
        elif isinstance(item, list):
            shapes.append(f"array[{len(item)}]")
        else:
            shapes.append(type(item).__name__)
    return f"{name}: " + ", ".join(shapes)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames", type=int, default=1)
    parser.add_argument("--rpc", choices=("loginV3", "getRoomChannel", "getRoomList",
                                          "roomList", "searchRoomListAllChannel",
                                          "getGlobalRoomChannel", "getHallConfig"))
    parser.add_argument("--rpc-params", default="[]", help="JSON array")
    parser.add_argument("--rpc-frames", type=int, default=1)
    args = parser.parse_args()
    rpc_params = json.loads(args.rpc_params)
    if not isinstance(rpc_params, list):
        parser.error("--rpc-params must be a JSON array")
    page = (CAPTURES / "lobby_response.bin").read_bytes()
    vars = flashvars_from_page(page)
    try:
        extra = json.loads(unquote(vars["extParams"]))
    except (ValueError, TypeError) as exc:
        raise ValueError("invalid extParams in lobby page") from exc
    params = [vars["username"], vars["timestamp"], int(vars["isadult"]),
              vars["sign"], extra]
    payload = encode_apc("getUserCharacterState", params)
    frame = struct.pack(">I", len(payload) + 1) + b"\x00" + payload
    servers = endpoints(vars["resurl"])
    print("Captured server ID:", vars.get("serverId", "?"))
    print("Lobby endpoint candidates:", len(servers))
    for host, port in servers[:4]:
        try:
            with socket.create_connection((host, port), timeout=6) as conn:
                conn.settimeout(8)
                print("Connected:", host, port)
                conn.sendall(frame)
                for number in range(args.frames):
                    raw = read_packet(conn)
                    (CAPTURES / f"lobby_reply_{number}.bin").write_bytes(raw)
                    try:
                        print("Reply", number, safe_summary(decode_apc(raw)))
                    except AmfError as exc:
                        print("Reply", number, "AMF parse failed:", str(exc))
                if args.rpc:
                    login_params = [vars["username"], int(vars["isadult"]),
                                    vars["timestamp"], vars["sign"], 1, extra, ""]
                    request = encode_apc("loginV3", login_params)
                    conn.sendall(struct.pack(">I", len(request) + 1) + b"\x00" + request)
                    if args.rpc != "loginV3":
                        raw = read_packet(conn)
                        login_reply = decode_apc(raw)
                        print("Lobby login:", safe_summary(login_reply))
                        if login_reply.get("functionName") != "callBackLoginV3" or \
                                login_reply.get("parameters") != [1]:
                            raise ValueError("lobby login was not accepted")
                        user_req = encode_apc("getUserDataByLogin", [])
                        conn.sendall(struct.pack(">I", len(user_req) + 1) + b"\x00" + user_req)
                        user_reply = read_packet(conn)
                        (CAPTURES / "user_bootstrap.bin").write_bytes(user_reply)
                        print("User bootstrap reply bytes:", len(user_reply))
                        # Full user data contains private inventory and identity fields.
                        # It is required by the official login sequence, then discarded.
                        request = encode_apc(args.rpc, rpc_params)
                        conn.sendall(struct.pack(">I", len(request) + 1) + b"\x00" + request)
                    for number in range(args.rpc_frames):
                        raw = read_packet(conn)
                        (CAPTURES / f"lobby_rpc_{number}.bin").write_bytes(raw)
                        try:
                            print("RPC reply", number, safe_summary(decode_apc(raw)))
                        except AmfError as exc:
                            print("RPC reply", number, "AMF parse failed:", str(exc))
                return 0
        except (OSError, ConnectionError, ValueError) as exc:
            print("Endpoint failed:", host, port, type(exc).__name__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
