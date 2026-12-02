"""极简 Chrome DevTools Protocol 客户端（只用标准库）。

用途：MicroClient.exe 的 CEF 在 127.0.0.1:<port> 上开了调试端口，
这层接口能直接在大厅页面里执行 JS —— 也就是能直接调大厅的
`reciveGameguardData` 原生桥，把 method=234 的挑战交给
MicroClient 自己的 GameGuardManager。

只实现了需要的最小集合：`/json` 列举页面、Runtime.evaluate。
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import time


class CDPError(RuntimeError):
    pass


def _http_get(host: str, port: int, path: str, timeout: float = 5.0) -> str:
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.sendall(
            f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\n"
            f"Connection: close\r\n\r\n".encode("ascii"))
        raw = b""
        head, _, body = b"", b"", b""
        while True:
            head, sep, body = raw.partition(b"\r\n\r\n")
            if sep:
                break
            chunk = sock.recv(65536)
            if not chunk:
                return ""
            raw += chunk
        length = None
        for line in head.split(b"\r\n"):
            if line.lower().startswith(b"content-length:"):
                try:
                    length = int(line.split(b":", 1)[1])
                except ValueError:
                    length = None
        deadline = time.time() + timeout
        while time.time() < deadline:
            if length is not None and len(body) >= length:
                break
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                break
            if not chunk:
                break
            body += chunk
    if b"chunked" in head.lower():
        out = bytearray()
        while body:
            size_line, _, rest = body.partition(b"\r\n")
            try:
                size = int(size_line.split(b";")[0], 16)
            except ValueError:
                break
            if size == 0:
                break
            out += rest[:size]
            body = rest[size + 2:]
        return out.decode("utf-8", "replace")
    return body.decode("utf-8", "replace")


def list_targets(host: str = "127.0.0.1", port: int = 2012,
                 timeout: float = 5.0) -> list[dict]:
    try:
        return json.loads(_http_get(host, port, "/json", timeout) or "[]")
    except (OSError, ValueError):
        return []


def discover_port(pids: list[int] | None = None, host: str = "127.0.0.1") -> int | None:
    """在 127.0.0.1 上找 MicroClient 的调试端口（默认 2012，也扫描附近端口）。"""
    candidates = [2012] + list(range(2012, 2032))
    env = os.environ.get("SSJJ_CEF_PORT")
    if env and env.isdigit():
        candidates.insert(0, int(env))
    for port in dict.fromkeys(candidates):
        if list_targets(host, port, timeout=0.6):
            return port
    return None


class CDP:
    """一条到 page target 的 WebSocket 连接。"""

    def __init__(self, ws_url: str, timeout: float = 8.0) -> None:
        self.timeout = timeout
        self._id = 0
        self._buf = b""
        _, _, rest = ws_url.partition("://")
        hostport, _, path = rest.partition("/")
        host, _, port_text = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port_text or 80)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        self.sock.sendall(
            f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\n"
            f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            .encode("ascii"))
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CDPError("websocket handshake closed")
            head += chunk
        if b"101" not in head.split(b"\r\n")[0]:
            raise CDPError(f"websocket upgrade failed: {head[:120]!r}")
        self._buf = head.split(b"\r\n\r\n", 1)[1]

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def _send(self, text: str) -> None:
        payload = text.encode("utf-8")
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        mask = os.urandom(4)
        header += mask
        self.sock.sendall(bytes(header) + bytes(b ^ mask[i % 4]
                                                for i, b in enumerate(payload)))

    def _recv_frame(self) -> str:
        def need(n: int) -> bytes:
            while len(self._buf) < n:
                chunk = self.sock.recv(65536)
                if not chunk:
                    raise CDPError("websocket closed")
                self._buf += chunk
            return self._buf

        data = need(2)
        while len(data) < 2:
            data += self.sock.recv(2 - len(data))
        opcode = data[0] & 0x0F
        masked = data[1] & 0x80
        length = data[1] & 0x7F
        offset = 2
        need(offset)
        if length == 126:
            need(offset + 2)
            length = struct.unpack(">H", self._buf[offset:offset + 2])[0]
            offset += 2
        elif length == 127:
            need(offset + 8)
            length = struct.unpack(">Q", self._buf[offset:offset + 8])[0]
            offset += 8
        extra = 4 if masked else 0
        need(offset + extra + length)
        mask = self._buf[offset:offset + extra]
        body = self._buf[offset + extra:offset + extra + length]
        self._buf = self._buf[offset + extra + length:]
        if masked:
            body = bytes(b ^ mask[i % 4] for i, b in enumerate(body))
        if opcode == 0x8:
            raise CDPError("websocket closed by peer")
        if opcode in (0x9, 0x0A):
            return self._recv_frame()
        return body.decode("utf-8", "replace")

    def call(self, method: str, params: dict | None = None,
             timeout: float | None = None) -> dict:
        self._id += 1
        want = self._id
        self._send(json.dumps({"id": want, "method": method,
                               "params": params or {}}, ensure_ascii=False))
        deadline = time.time() + (timeout or self.timeout)
        while time.time() < deadline:
            try:
                self.sock.settimeout(max(0.2, deadline - time.time()))
                message = self._recv_frame()
            except socket.timeout:
                continue
            try:
                data = json.loads(message)
            except ValueError:
                continue
            if data.get("id") == want:
                if "error" in data:
                    raise CDPError(str(data["error"]))
                return data.get("result", {})
        raise CDPError(f"{method} timeout")

    def evaluate(self, expression: str, timeout: float | None = None):
        result = self.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
            "userGesture": True,
        }, timeout=timeout)
        if result.get("exceptionDetails"):
            raise CDPError(result["exceptionDetails"].get("text")
                           or str(result["exceptionDetails"]))
        return result.get("result", {}).get("value")


def connect(port: int | None = None, match: str = "") -> CDP:
    port = port or discover_port()
    if not port:
        raise CDPError("没有发现 MicroClient 的 CEF 调试端口")
    targets = [t for t in list_targets("127.0.0.1", port) if t.get("type") == "page"]
    if match:
        targets = [t for t in targets if match in (t.get("url") or "")
                   or match in (t.get("title") or "")] or targets
    if not targets:
        raise CDPError("调试端口上没有 page target")
    return CDP(targets[0]["webSocketDebuggerUrl"])


if __name__ == "__main__":
    port = discover_port()
    print("port:", port)
    for target in (list_targets("127.0.0.1", port) if port else []):
        print(target.get("type"), target.get("title"), target.get("url"))
    if port:
        session = connect(port)
        print(session.evaluate("document.title"))
        session.close()
