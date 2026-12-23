r"""514 桥接 TCP 服务端（修复 0.5 秒空闲断连缺陷 + 增加库存版本与连接等待原语）。"""

from __future__ import annotations

import logging
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from core.events import bus
from core.log import get_logger

from . import wire
from .amf3 import AmfError, decode_apc

log = get_logger("bridge.server")

CallHandler = Callable[["Call"], None]


@dataclass
class Call:
    method: str
    ip: str
    port: int
    function: str
    params: list[Any]
    compressed: bool = False
    body: bytes = b""
    received_at: float = field(default_factory=time.time)

    @property
    def endpoint(self) -> str:
        return "%s:%d" % (self.ip, self.port)

    @property
    def direction(self) -> str:
        if self.method == wire.METHOD_SEND:
            return "c2s"
        if self.method == wire.METHOD_RECV:
            return "s2c"
        return self.method

    def __str__(self) -> str:
        args = ", ".join(_brief(p) for p in self.params)
        return "%s %s(%s)" % (self.direction, self.function, args)


def _brief(value: Any, limit: int = 60) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…"


class BridgeServer:
    """监听 TCP 端口（默认 514），收/发 aressoul.dll 的桥接帧。"""

    def __init__(self, host: str = "0.0.0.0", port: int = 514, keep_history: int = 4000) -> None:
        self.host = host
        self.port = port
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._clients: list[socket.socket] = []
        self._clients_lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._connect_event = threading.Event()
        self._storage_cond = threading.Condition()

        self.endpoints: dict[str, float] = {}
        self.history: list[Call] = []
        self._history_max = keep_history
        self._handlers: dict[str, list[CallHandler]] = {}
        self._any_handlers: list[CallHandler] = []
        self._waiters: dict[tuple[str, int | None], threading.Event] = {}
        self.userdata: dict[str, Any] | None = None
        self.storage_source: str = ""
        self.storage_version: int = 0
        self.commands: list[str] = []

    @property
    def listening(self) -> bool:
        return self._sock is not None and not self._stop.is_set()

    @property
    def bound_port(self) -> int:
        if self._sock is not None:
            try:
                return int(self._sock.getsockname()[1])
            except OSError:
                pass
        return self.port

    def start(self, timeout: float = 5.0) -> "BridgeServer":
        if self.listening:
            return self
        self._stop.clear()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((self.host, self.port))
            sock.listen(8)
            sock.settimeout(0.4)
        except OSError:
            sock.close()
            raise
        self._sock = sock
        self._thread = threading.Thread(target=self._accept_loop, name="ssjj-bridge-accept", daemon=True)
        self._thread.start()
        log.info("bridge listening on %s:%d", self.host, self.bound_port)
        return self

    def stop(self) -> None:
        self._stop.set()
        with self._clients_lock:
            clients = list(self._clients)
            self._clients.clear()
            self._connect_event.clear()
        for client in clients:
            try:
                client.close()
            except OSError:
                pass
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        with self._storage_cond:
            self._storage_cond.notify_all()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def __enter__(self) -> "BridgeServer":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    @property
    def connected(self) -> int:
        with self._clients_lock:
            return len(self._clients)

    def wait_connected(self, timeout: float = 3.0) -> bool:
        if self.connected > 0:
            return True
        return self._connect_event.wait(timeout=max(0.0, timeout))

    def wait_storage_update(self, after_version: int, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        with self._storage_cond:
            while self.storage_version <= after_version and not self._stop.is_set():
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return False
                self._storage_cond.wait(timeout=min(rem, 0.25))
            return self.storage_version > after_version

    def _accept_loop(self) -> None:
        while not self._stop.is_set() and self._sock is not None:
            try:
                client, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            client.settimeout(0.5)
            with self._clients_lock:
                self._clients.append(client)
                self._connect_event.set()
                count = len(self._clients)
            log.info("dll attached from %s:%d (total=%d)", addr[0], addr[1], count)
            bus.emit("bridge.connected", {"addr": "%s:%d" % (addr[0], addr[1]), "connected": count})
            threading.Thread(
                target=self._read_loop,
                args=(client,),
                daemon=True,
                name="ssjj-bridge-conn",
            ).start()

    def _read_loop(self, client: socket.socket) -> None:
        assemblers: dict[tuple[str, str, int], wire.FrameAssembler] = {}
        try:
            while not self._stop.is_set():
                try:
                    header = _recv_exact(client, 16, self._stop)
                except socket.timeout:
                    # 关键修复：空闲超时是正常保活轮询，绝不能断开 DLL 连接！
                    continue
                if header is None:
                    break
                method, ip, port, length = wire.parse_outer_header(header)
                payload = b"" if length == 0 else _recv_exact(client, length, self._stop, allow_idle_timeout=False)
                if payload is None:
                    break
                if ip != "0.0.0.0" or port != 0:
                    self.endpoints["%s:%d" % (ip, port)] = time.time()
                if method == wire.METHOD_CMD:
                    text = payload.decode("utf-8", "replace")
                    self.commands.append(text)
                    self._dispatch_command(text)
                    continue
                key = (method, ip, port)
                assembler = assemblers.setdefault(key, wire.FrameAssembler())
                try:
                    frames = assembler.feed(payload)
                except wire.WireError as exc:
                    log.warning("bad frame stream %s: %s", key, exc)
                    assembler.reset()
                    continue
                for frame in frames:
                    self._handle_inner(method, ip, port, frame)
        except (ConnectionError, OSError) as exc:
            if not self._stop.is_set():
                log.info("conn closed: %s", exc)
        finally:
            with self._clients_lock:
                if client in self._clients:
                    self._clients.remove(client)
                count = len(self._clients)
                if count == 0:
                    self._connect_event.clear()
            try:
                client.close()
            except OSError:
                pass
            bus.emit("bridge.disconnected", {"connected": count})

    def _handle_inner(self, method: str, ip: str, port: int, frame: wire.InnerFrame) -> None:
        try:
            apc = decode_apc(frame.body)
        except (AmfError, ValueError) as exc:
            log.debug("non-APC body (%d B) method=%s: %s", len(frame.body), method, exc)
            return
        call = Call(
            method=method,
            ip=ip,
            port=port,
            function=str(apc.get("functionName") or ""),
            params=list(apc.get("parameters") or []),
            compressed=frame.compressed,
            body=frame.body,
        )
        self.history.append(call)
        if len(self.history) > self._history_max:
            del self.history[: len(self.history) - self._history_max]
        if call.function in ("callBackGetUserDataByLogin", "callbackUserDataByLogin") or method in (
            wire.METHOD_STG_SNAPSHOT,
            wire.METHOD_STG_LIVE,
        ):
            self._absorb_storage(method, call)
        self._dispatch(call)

    def _absorb_storage(self, method: str, call: Call) -> None:
        source = "内存实时" if method == wire.METHOD_STG_LIVE else "登录快照"
        if call.params and isinstance(call.params[0], dict):
            userdata = call.params[0]
            storage = userdata.get("storageMap") or userdata.get("storageMetaMap")
            if isinstance(storage, dict) and storage:
                with self._storage_cond:
                    self.userdata = userdata
                    self.storage_source = source
                    self.storage_version += 1
                    ver = self.storage_version
                    self._storage_cond.notify_all()
                log.info(
                    "storage from %s (v%d): %d items, player=%s",
                    source,
                    ver,
                    len(storage),
                    userdata.get("playerName"),
                )
                bus.emit(
                    "bridge.storage_updated",
                    {"source": source, "count": len(storage), "version": ver},
                )

    def on(self, function: str, handler: CallHandler) -> CallHandler:
        self._handlers.setdefault(function, []).append(handler)
        return handler

    def on_any(self, handler: CallHandler) -> CallHandler:
        self._any_handlers.append(handler)
        return handler

    def _dispatch(self, call: Call) -> None:
        if log.isEnabledFor(logging.DEBUG):
            log.debug("%s", call)
        for handler in list(self._handlers.get(call.function, ())) + list(self._any_handlers):
            try:
                handler(call)
            except Exception:  # noqa: BLE001
                log.exception("handler failed for %s", call.function)
        for key in ((call.function, call.port), (call.function, None)):
            ev = self._waiters.get(key)
            if ev is not None:
                ev.set()

    def _dispatch_command(self, text: str) -> None:
        for handler in list(self._handlers.get("$cmd", ())):
            try:
                handler(text)  # type: ignore[arg-type]
            except Exception:  # noqa: BLE001
                log.exception("command handler failed")

    def wait_for(self, function: str, timeout: float = 5.0, port: int | None = None) -> Call | None:
        key = (function, port)
        event = threading.Event()
        self._waiters[key] = event
        try:
            if event.wait(timeout):
                for call in reversed(self.history):
                    if call.function == function and (port is None or call.port == port):
                        return call
            return None
        finally:
            self._waiters.pop(key, None)

    def last(self, function: str) -> Call | None:
        for call in reversed(self.history):
            if call.function == function:
                return call
        return None

    def _broadcast(self, data: bytes) -> int:
        with self._clients_lock:
            clients = list(self._clients)
        sent = 0
        with self._send_lock:
            for client in clients:
                try:
                    client.sendall(data)
                    sent += 1
                except OSError:
                    with self._clients_lock:
                        if client in self._clients:
                            self._clients.remove(client)
                        if not self._clients:
                            self._connect_event.clear()
        return sent

    def send_command(self, command: str) -> int:
        log.info("cdmg %s", command)
        return self._broadcast(wire.build_command(command))

    def send_call(
        self,
        function: str,
        params: list[Any],
        endpoint: str | None = None,
        method: str = wire.METHOD_SEND,
        compress: bool = False,
    ) -> int:
        ip, port = self._resolve_endpoint(endpoint)
        data = wire.build_call(function, params, ip, port, method=method, compress=compress)
        log.info("%s %s -> %s (%d B)", method, function, "%s:%d" % (ip, port), len(data))
        return self._broadcast(data)

    def send_raw_inner(
        self,
        body: bytes,
        ip: str,
        port: int,
        method: str = wire.METHOD_SEND,
        compress: bool = False,
    ) -> int:
        payload = wire.build_inner(body, compress=compress)
        return self._broadcast(wire.build_outer(method, ip, port, payload))

    def _resolve_endpoint(self, endpoint: str | None) -> tuple[str, int]:
        if endpoint:
            ip, _, port = endpoint.rpartition(":")
            return ip, int(port)
        if not self.endpoints:
            raise RuntimeError("尚未捕获到大厅连接端点：请在微端大厅内任意切换页面或重新登录后重试")
        latest = max(self.endpoints.items(), key=lambda kv: kv[1])[0]
        ip, _, port = latest.rpartition(":")
        return ip, int(port)

    def request_storage(self) -> int:
        return self.send_command("GetStorageMap")

    def request_storage_live(self) -> int:
        return self.send_command("GetStorageMapLive")


def _recv_exact(
    sock: socket.socket,
    size: int,
    stop_event: threading.Event | None = None,
    allow_idle_timeout: bool = True,
) -> bytes | None:
    buf = bytearray()
    while len(buf) < size:
        if stop_event is not None and stop_event.is_set():
            return None
        try:
            chunk = sock.recv(size - len(buf))
        except socket.timeout:
            if buf or not allow_idle_timeout:
                continue
            raise
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)
