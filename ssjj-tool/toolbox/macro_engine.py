# -*- coding: utf-8 -*-
"""自定义按键宏 Python 桥接层与 JSON 配置仓库。

定位：本机输入模拟（类似罗技 G HUB / 雷蛇 Synapse 宏功能），
通过 ctypes 与原生 C++ DLL（macro_engine.dll）通信，不读写任何游戏进程内存。
"""
from __future__ import annotations

import atexit
import ctypes
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

# Step kinds (match native/macro_engine/macro_engine.cpp)
STEP_KEY_DOWN = 1
STEP_KEY_UP = 2
STEP_MOUSE_MOVE = 3
STEP_MOUSE_DOWN = 4
STEP_MOUSE_UP = 5
STEP_MOUSE_WHEEL = 6
STEP_MOUSE_HWHEEL = 7
STEP_DELAY = 8
STEP_WAIT_STATE = 9  # wait until a client runtime state matches: vk=state_id, x=expected, delay_ms=timeout

STEP_KIND_LABELS = {
    STEP_KEY_DOWN: "键盘按下",
    STEP_KEY_UP: "键盘释放",
    STEP_MOUSE_MOVE: "鼠标移动",
    STEP_MOUSE_DOWN: "鼠标按下",
    STEP_MOUSE_UP: "鼠标释放",
    STEP_MOUSE_WHEEL: "垂直滚轮",
    STEP_MOUSE_HWHEEL: "水平滚轮",
    STEP_DELAY: "固定延时",
    STEP_WAIT_STATE: "等待客户端状态",
}

# Client runtime states published by the in-game input-adapter bridge
STATE_GROUND = 1
STATE_WEAPON_SLOT = 2

STATE_LABELS = {
    STATE_GROUND: "落地状态",
    STATE_WEAPON_SLOT: "武器槽",
}

FLAG_EXTENDED = 1 << 0
FLAG_CLIENT_COORD = 1 << 1

MODE_ONCE = 0
MODE_HOLD = 1
MODE_TOGGLE = 2

MODE_LABELS = {
    MODE_ONCE: "按下触发一次",
    MODE_HOLD: "按住循环播放",
    MODE_TOGGLE: "按一下开关切换",
}

EVT_PLAY_STARTED = 1
EVT_PLAY_FINISHED = 2
EVT_PLAY_STOPPED = 3
EVT_RECORD_STARTED = 4
EVT_RECORD_STOPPED = 5
EVT_SINK_STATE_CHANGED = 6  # detail: 1 = 游戏内输入桥已连接, 0 = 已断开（回退 SendInput）

MOD_BIT_CTRL = 1 << 0
MOD_BIT_SHIFT = 1 << 1
MOD_BIT_ALT = 1 << 2
MOD_BIT_WIN = 1 << 3

MOUSE_BTN_LABELS = {
    1: "左键",
    2: "右键",
    3: "中键",
    4: "侧键 X1",
    5: "侧键 X2",
}

# Common Win32 virtual key names
_VK_NAMES: dict[int, str] = {
    0x01: "鼠标左键",
    0x02: "鼠标右键",
    0x04: "鼠标中键",
    0x05: "鼠标侧键X1",
    0x06: "鼠标侧键X2",
    0x08: "Backspace",
    0x09: "Tab",
    0x0D: "Enter",
    0x10: "Shift",
    0x11: "Ctrl",
    0x12: "Alt",
    0x13: "Pause",
    0x14: "CapsLock",
    0x1B: "Esc",
    0x20: "Space",
    0x21: "PageUp",
    0x22: "PageDown",
    0x23: "End",
    0x24: "Home",
    0x25: "Left",
    0x26: "Up",
    0x27: "Right",
    0x28: "Down",
    0x2C: "PrintScreen",
    0x2D: "Insert",
    0x2E: "Delete",
    0x5B: "LWin",
    0x5C: "RWin",
    0x6A: "Num*",
    0x6B: "Num+",
    0x6D: "Num-",
    0x6E: "Num.",
    0x6F: "Num/",
    0x90: "NumLock",
    0x91: "ScrollLock",
    0xA0: "LShift",
    0xA1: "RShift",
    0xA2: "LCtrl",
    0xA3: "RCtrl",
    0xA4: "LAlt",
    0xA5: "RAlt",
    0xBA: ";",
    0xBB: "=",
    0xBC: ",",
    0xBD: "-",
    0xBE: ".",
    0xBF: "/",
    0xC0: "`",
    0xDB: "[",
    0xDC: "\\",
    0xDD: "]",
    0xDE: "'",
}
for _c in range(ord("0"), ord("9") + 1):
    _VK_NAMES[_c] = chr(_c)
for _c in range(ord("A"), ord("Z") + 1):
    _VK_NAMES[_c] = chr(_c)
for _i in range(1, 25):
    _VK_NAMES[0x6F + _i] = f"F{_i}"
for _i in range(10):
    _VK_NAMES[0x60 + _i] = f"Num{_i}"

_NAME_TO_VK: dict[str, int] = {v.lower(): k for k, v in _VK_NAMES.items()}


def vk_to_name(vk: int) -> str:
    vk = int(vk or 0)
    if vk == 0:
        return "未绑定"
    return _VK_NAMES.get(vk, f"VK_0x{vk:02X}")


def name_to_vk(name: str) -> int:
    s = str(name or "").strip()
    if not s:
        return 0
    low = s.lower()
    if low in _NAME_TO_VK:
        return _NAME_TO_VK[low]
    if low.startswith("vk_0x"):
        try:
            return int(low[5:], 16)
        except ValueError:
            return 0
    if low.startswith("0x"):
        try:
            return int(low, 16)
        except ValueError:
            return 0
    try:
        return int(low)
    except ValueError:
        return 0


def format_hotkey(vk: int, mods: int) -> str:
    vk = int(vk or 0)
    mods = int(mods or 0)
    if vk == 0:
        return "未绑定"
    parts = []
    if mods & MOD_BIT_CTRL:
        parts.append("Ctrl")
    if mods & MOD_BIT_SHIFT:
        parts.append("Shift")
    if mods & MOD_BIT_ALT:
        parts.append("Alt")
    if mods & MOD_BIT_WIN:
        parts.append("Win")
    key_name = vk_to_name(vk)
    if key_name not in parts:
        parts.append(key_name)
    return " + ".join(parts)


def format_step_detail(step: dict) -> str:
    kind = int(step.get("kind") or 0)
    vk = int(step.get("vk") or 0)
    x = int(step.get("x") or 0)
    y = int(step.get("y") or 0)
    wheel = int(step.get("wheel") or 0)
    flags = int(step.get("flags") or 0)
    coord_tag = "窗口" if (flags & FLAG_CLIENT_COORD) else "屏幕"
    if kind in (STEP_KEY_DOWN, STEP_KEY_UP):
        ext = " [扩展]" if (flags & FLAG_EXTENDED) else ""
        return f"{vk_to_name(vk)} (scan={int(step.get('scan') or 0)}){ext}"
    if kind == STEP_MOUSE_MOVE:
        return f"{coord_tag} ({x}, {y})"
    if kind in (STEP_MOUSE_DOWN, STEP_MOUSE_UP):
        btn = MOUSE_BTN_LABELS.get(vk, f"键{vk}")
        return f"{btn} @ {coord_tag} ({x}, {y})"
    if kind in (STEP_MOUSE_WHEEL, STEP_MOUSE_HWHEEL):
        direction = "上/右" if wheel > 0 else "下/左"
        return f"滚轮 {wheel:+d} ({direction})"
    if kind == STEP_DELAY:
        return f"等待 {float(step.get('delay_ms') or 0):.1f} ms"
    if kind == STEP_WAIT_STATE:
        state_id = int(step.get("vk") or 0)
        expected = int(step.get("x") or 0)
        timeout = float(step.get("delay_ms") or 0)
        label = STATE_LABELS.get(state_id, f"状态#{state_id}")
        return f"等待 {label} = {expected} (超时 {timeout:.0f} ms)"
    return "-"


def find_dll_path() -> Path | None:
    """Locate macro_engine.dll in dev or frozen PyInstaller layout."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        exe_dir = Path(sys.executable).parent
        candidates.extend([
            meipass / "assets" / "macro" / "macro_engine.dll",
            exe_dir / "assets" / "macro" / "macro_engine.dll",
            exe_dir / "macro_engine.dll",
        ])
    here = Path(__file__).resolve()
    # ssjj-tool/toolbox/macro_engine.py -> ssjj-tool/assets/macro/macro_engine.dll
    candidates.extend([
        here.parents[1] / "assets" / "macro" / "macro_engine.dll",
        here.parent / "macro_engine.dll",
    ])
    for p in candidates:
        if p.is_file():
            return p
    return None


class MacroStepC(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("kind", ctypes.c_uint32),
        ("vk", ctypes.c_uint32),
        ("scan", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("x", ctypes.c_int32),
        ("y", ctypes.c_int32),
        ("wheel", ctypes.c_int32),
        ("delay_ms", ctypes.c_double),
    ]


class MacroBindingC(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("id", ctypes.c_uint32),
        ("mode", ctypes.c_uint32),
        ("trigger_vk", ctypes.c_uint32),
        ("trigger_mods", ctypes.c_uint32),
        ("step_count", ctypes.c_uint32),
        ("steps", ctypes.POINTER(MacroStepC)),
    ]


RECORD_CB_TYPE = ctypes.WINFUNCTYPE(None, ctypes.POINTER(MacroStepC), ctypes.c_void_p)
EVENT_CB_TYPE = ctypes.WINFUNCTYPE(None, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p)

# cdecl callbacks for the client input-sink / state-query hooks (match native InputSinkApi)
STATE_QUERY_CB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int)
SINK_ACTIVE_CB = ctypes.CFUNCTYPE(ctypes.c_int)
SINK_KEY_CB = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_int)
SINK_MOUSE_MOVE_CB = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_int, ctypes.c_int)
SINK_BTN_CB = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_int)
SINK_WHEEL_CB = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_int)


class InputSinkApiC(ctypes.Structure):
    _fields_ = [
        ("is_active", SINK_ACTIVE_CB),
        ("deliver_key", SINK_KEY_CB),
        ("deliver_mouse_move", SINK_MOUSE_MOVE_CB),
        ("deliver_mouse_btn", SINK_BTN_CB),
        ("deliver_mouse_wheel", SINK_WHEEL_CB),
    ]


class MacroEngineClient:
    """Thread-safe ctypes bridge to macro_engine.dll."""

    def __init__(self, dll_path: Path | None = None):
        self.dll_path = dll_path or find_dll_path()
        self._dll = None
        self._initialized = False
        self._lock = threading.RLock()
        self._rec_cb_ref = None
        self._evt_cb_ref = None
        self._state_query_ref = None
        self._sink_refs: list = []
        self._on_record: Callable[[dict], None] | None = None
        self._on_event: Callable[[int, int, int], None] | None = None
        self.last_error = ""

    @property
    def available(self) -> bool:
        return self.dll_path is not None and self.dll_path.is_file()

    def _load(self) -> bool:
        if self._dll is not None:
            return True
        if not self.available:
            self.last_error = "未找到 macro_engine.dll"
            return False
        try:
            dll = ctypes.WinDLL(str(self.dll_path))
            dll.macro_init.argtypes = [RECORD_CB_TYPE, EVENT_CB_TYPE, ctypes.c_void_p]
            dll.macro_init.restype = ctypes.c_int

            dll.macro_shutdown.argtypes = []
            dll.macro_shutdown.restype = None

            dll.macro_set_enabled.argtypes = [ctypes.c_int]
            dll.macro_set_enabled.restype = ctypes.c_int

            dll.macro_set_target_window.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
            dll.macro_set_target_window.restype = ctypes.c_int

            dll.macro_set_stop_hotkey.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
            dll.macro_set_stop_hotkey.restype = ctypes.c_int

            dll.macro_clear_bindings.argtypes = []
            dll.macro_clear_bindings.restype = ctypes.c_int

            dll.macro_set_binding.argtypes = [ctypes.POINTER(MacroBindingC)]
            dll.macro_set_binding.restype = ctypes.c_int

            dll.macro_start_record.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
            dll.macro_start_record.restype = ctypes.c_int

            dll.macro_stop_record.argtypes = []
            dll.macro_stop_record.restype = ctypes.c_int

            dll.macro_trigger_play.argtypes = [ctypes.c_uint32]
            dll.macro_trigger_play.restype = ctypes.c_int

            dll.macro_emergency_stop.argtypes = []
            dll.macro_emergency_stop.restype = ctypes.c_int

            dll.macro_get_status.argtypes = [
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_uint32),
            ]
            dll.macro_get_status.restype = ctypes.c_int

            dll.macro_is_target_active.argtypes = []
            dll.macro_is_target_active.restype = ctypes.c_int

            dll.macro_set_peer.argtypes = [ctypes.c_wchar_p]
            dll.macro_set_peer.restype = ctypes.c_int

            dll.macro_bridge_connected.argtypes = []
            dll.macro_bridge_connected.restype = ctypes.c_int

            dll.macro_set_state_query.argtypes = [STATE_QUERY_CB]
            dll.macro_set_state_query.restype = ctypes.c_int

            dll.macro_set_input_sink.argtypes = [ctypes.POINTER(InputSinkApiC)]
            dll.macro_set_input_sink.restype = ctypes.c_int

            dll.macro_get_peer_stats.argtypes = [
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_uint64),
                ctypes.POINTER(ctypes.c_uint64),
            ]
            dll.macro_get_peer_stats.restype = ctypes.c_int

            self._dll = dll
            self.last_error = ""
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"加载 macro_engine.dll 失败: {exc}"
            return False

    def init(
        self,
        on_record: Callable[[dict], None] | None = None,
        on_event: Callable[[int, int, int], None] | None = None,
    ) -> bool:
        with self._lock:
            self._on_record = on_record
            self._on_event = on_event
            if not self._load():
                return False

            if self._rec_cb_ref is None:
                def _rec_trampoline(ptr, _ud):
                    cb = self._on_record
                    if cb and ptr:
                        s = ptr.contents
                        cb({
                            "kind": int(s.kind),
                            "vk": int(s.vk),
                            "scan": int(s.scan),
                            "flags": int(s.flags),
                            "x": int(s.x),
                            "y": int(s.y),
                            "wheel": int(s.wheel),
                            "delay_ms": round(float(s.delay_ms), 2),
                        })

                def _evt_trampoline(evt_type, macro_id, detail, _ud):
                    cb = self._on_event
                    if cb:
                        cb(int(evt_type), int(macro_id), int(detail))

                self._rec_cb_ref = RECORD_CB_TYPE(_rec_trampoline)
                self._evt_cb_ref = EVENT_CB_TYPE(_evt_trampoline)

            ok = self._dll.macro_init(self._rec_cb_ref, self._evt_cb_ref, None)
            self._initialized = bool(ok)
            if not ok:
                self.last_error = "底层键鼠钩子安装失败（请确认未被安全软件拦截）"
            return self._initialized

    def shutdown(self) -> None:
        with self._lock:
            if self._dll is not None and self._initialized:
                try:
                    self._dll.macro_shutdown()
                except Exception:
                    pass
            self._initialized = False

    def set_enabled(self, enabled: bool) -> bool:
        with self._lock:
            if not self._initialized:
                return False
            return bool(self._dll.macro_set_enabled(1 if enabled else 0))

    def set_target_window(self, proc_substr: str = "", title_substr: str = "") -> bool:
        with self._lock:
            if not self._initialized:
                return False
            return bool(self._dll.macro_set_target_window(proc_substr or "", title_substr or ""))

    def set_stop_hotkey(self, vk: int, mods: int = 0) -> bool:
        with self._lock:
            if not self._initialized:
                return False
            return bool(self._dll.macro_set_stop_hotkey(int(vk), int(mods)))

    def sync_bindings(self, macros: list[dict]) -> bool:
        with self._lock:
            if not self._initialized:
                return False
            self._dll.macro_clear_bindings()
            for idx, m in enumerate(macros, start=1):
                if not m.get("enabled", True):
                    continue
                mid = int(m.get("runtime_id") or idx)
                m["runtime_id"] = mid
                steps = m.get("steps") or []
                arr = (MacroStepC * len(steps))()
                for i, s in enumerate(steps):
                    arr[i].kind = int(s.get("kind") or 0)
                    arr[i].vk = int(s.get("vk") or 0)
                    arr[i].scan = int(s.get("scan") or 0)
                    arr[i].flags = int(s.get("flags") or 0)
                    arr[i].x = int(s.get("x") or 0)
                    arr[i].y = int(s.get("y") or 0)
                    arr[i].wheel = int(s.get("wheel") or 0)
                    arr[i].delay_ms = float(s.get("delay_ms") or 0.0)
                b = MacroBindingC()
                b.id = mid
                b.mode = int(m.get("mode") or 0)
                b.trigger_vk = int(m.get("trigger_vk") or 0)
                b.trigger_mods = int(m.get("trigger_mods") or 0)
                b.step_count = len(steps)
                b.steps = ctypes.cast(arr, ctypes.POINTER(MacroStepC)) if steps else None
                self._dll.macro_set_binding(ctypes.byref(b))
            return True

    def start_record(
        self,
        record_mouse_move: bool = True,
        min_move_interval_ms: int = 15,
        use_client_coords: bool = True,
    ) -> bool:
        with self._lock:
            if not self._initialized:
                return False
            return bool(self._dll.macro_start_record(
                1 if record_mouse_move else 0,
                max(1, int(min_move_interval_ms)),
                1 if use_client_coords else 0,
            ))

    def stop_record(self) -> bool:
        with self._lock:
            if not self._initialized:
                return False
            return bool(self._dll.macro_stop_record())

    def trigger_play(self, runtime_id: int) -> bool:
        with self._lock:
            if not self._initialized:
                return False
            return bool(self._dll.macro_trigger_play(int(runtime_id)))

    def emergency_stop(self) -> bool:
        with self._lock:
            if not self._initialized:
                return False
            return bool(self._dll.macro_emergency_stop())

    def get_status(self) -> dict:
        with self._lock:
            if not self._initialized:
                return {"enabled": False, "recording": False, "playing": False, "active_id": 0}
            en = ctypes.c_int(0)
            rec = ctypes.c_int(0)
            pl = ctypes.c_int(0)
            aid = ctypes.c_uint32(0)
            self._dll.macro_get_status(ctypes.byref(en), ctypes.byref(rec), ctypes.byref(pl), ctypes.byref(aid))
            return {
                "enabled": bool(en.value),
                "recording": bool(rec.value),
                "playing": bool(pl.value),
                "active_id": int(aid.value),
            }

    def is_target_active(self) -> bool:
        with self._lock:
            if not self._initialized:
                return False
            return bool(self._dll.macro_is_target_active())

    # ---- client input-adapter bridge ----

    def set_peer(self, pipe_name: str = "ssjj-macro-peer") -> bool:
        """Start hosting the named-pipe server the in-game adapter connects to. No peer
        connected means playback falls back to plain SendInput."""
        with self._lock:
            if not self._initialized:
                return False
            return bool(self._dll.macro_set_peer(pipe_name or "ssjj-macro-peer"))

    def bridge_connected(self) -> bool:
        with self._lock:
            if not self._initialized:
                return False
            return bool(self._dll.macro_bridge_connected())

    def set_state_query(self, fn) -> bool:
        """Plug a Python state source (callable(int state_id)->int) used as the client-state
        provider. Pass None to clear and route queries through the named-pipe peer instead."""
        with self._lock:
            if not self._initialized:
                return False
            if fn is None:
                self._state_query_ref = None
                return bool(self._dll.macro_set_state_query(None))
            cb = STATE_QUERY_CB(fn)
            self._state_query_ref = cb
            return bool(self._dll.macro_set_state_query(cb))

    def set_input_sink(self, active=None, key=None, move=None, btn=None, wheel=None) -> bool:
        """Install an explicit in-process input sink (Python callbacks). Mainly for local
        test harnesses; the named-pipe peer is the normal production path."""
        with self._lock:
            if not self._initialized:
                return False
            if not any((active, key, move, btn, wheel)):
                self._sink_refs = []
                return bool(self._dll.macro_set_input_sink(None))
            # Wrap plain callables into the ctypes function-pointer types the struct expects
            # (assigning a raw Python function to a CFUNCTYPE field raises TypeError).
            def _wrap(cb, ctype):
                if cb is None:
                    return None
                return cb if isinstance(cb, ctype) else ctype(cb)

            active_cb = _wrap(active, SINK_ACTIVE_CB)
            key_cb = _wrap(key, SINK_KEY_CB)
            move_cb = _wrap(move, SINK_MOUSE_MOVE_CB)
            btn_cb = _wrap(btn, SINK_BTN_CB)
            wheel_cb = _wrap(wheel, SINK_WHEEL_CB)
            sink = InputSinkApiC()
            sink.is_active = active_cb or SINK_ACTIVE_CB(lambda: 1)
            sink.deliver_key = key_cb or SINK_KEY_CB(lambda _vk, _down: None)
            sink.deliver_mouse_move = move_cb or SINK_MOUSE_MOVE_CB(lambda _x, _y, _rel: None)
            sink.deliver_mouse_btn = btn_cb or SINK_BTN_CB(lambda _b, _down: None)
            sink.deliver_mouse_wheel = wheel_cb or SINK_WHEEL_CB(lambda _d, _h: None)
            # Keep every ctypes callback alive for as long as the native side holds the pointers.
            self._sink_refs = [sink, sink.is_active, sink.deliver_key, sink.deliver_mouse_move,
                               sink.deliver_mouse_btn, sink.deliver_mouse_wheel]
            return bool(self._dll.macro_set_input_sink(ctypes.byref(sink)))

    def get_peer_stats(self) -> dict:
        with self._lock:
            if not self._initialized:
                return {"connected": False, "in": 0, "out": 0}
            conn = ctypes.c_int(0)
            ni = ctypes.c_uint64(0)
            no = ctypes.c_uint64(0)
            self._dll.macro_get_peer_stats(ctypes.byref(conn), ctypes.byref(ni), ctypes.byref(no))
            return {
                "connected": bool(conn.value),
                "in": int(ni.value),
                "out": int(no.value),
            }


def list_visible_windows() -> list[dict]:
    """Enumerate visible top-level windows (title + process exe basename)."""
    results: list[dict] = []
    if sys.platform != "win32":
        return results
    try:
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        my_pid = os.getpid()

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd, _lp):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title:
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == my_pid:
                return True
            proc_name = ""
            h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if h:
                try:
                    pbuf = ctypes.create_unicode_buffer(512)
                    sz = wintypes.DWORD(512)
                    if kernel32.QueryFullProcessImageNameW(h, 0, pbuf, ctypes.byref(sz)):
                        proc_name = Path(pbuf.value).name
                finally:
                    kernel32.CloseHandle(h)
            results.append({"hwnd": int(hwnd), "title": title, "process": proc_name})
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    results.sort(key=lambda d: (d.get("process", "").lower(), d.get("title", "").lower()))
    return results


def default_storage_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    try:
        import boot
        base = Path(boot.bootstrap())
    except Exception:
        pass
    folder = base / "macros"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "macro_profiles.json"


def new_macro_dict(name: str = "新建宏") -> dict:
    return {
        "uid": uuid.uuid4().hex[:12],
        "runtime_id": int(time.time() * 1000) & 0x7FFFFFFF,
        "name": name,
        "enabled": True,
        "mode": MODE_ONCE,
        "trigger_vk": 0x75,  # F6
        "trigger_mods": 0,
        "steps": [],
    }


def _mk_step(kind: int, **kw) -> dict:
    step = {"kind": kind, "vk": 0, "scan": 0, "flags": 0, "x": 0, "y": 0, "wheel": 0, "delay_ms": 0.0}
    step.update({k: v for k, v in kw.items() if v is not None})
    return step


def state_wait_step(state_id: int, expected: int, timeout_ms: float = 500.0) -> dict:
    """等待客户端运行时状态到达期望值：vk=state_id，x=expected，delay_ms=超时。

    需要游戏内注入的输入适配桥（native/macro_engine/inproc_bridge）才能生效；
    桥未连接（且未挂 Python 状态源）时该步骤直接跳过，不会拖慢宏。
    timeout_ms<=0 表示只查一次当前状态，不等待。
    """
    return _mk_step(STEP_WAIT_STATE, vk=int(state_id), x=int(expected), delay_ms=float(timeout_ms))


def build_bhop_macro(trigger_vk: int = 0x75, trigger_mods: int = 0, mode: int = MODE_HOLD,
                     name: str = "连跳") -> dict:
    """连跳宏：等落地 -> 松开 -> 按下（新的按键沿触发起跳）-> 等离地 -> 松开。

    接入游戏内输入桥时按「落地状态」同步起跳；未接桥时等待步骤自动跳过，
    靠每步 25ms 的固定节奏保证按下/抬起都能被游戏帧读到，退化为定时连点空格。
    mode 可选 MODE_HOLD（长按循环）/ MODE_TOGGLE（按下触发循环，再按一次停止）。
    """
    m = new_macro_dict(name)
    m["mode"] = int(mode)
    m["trigger_vk"] = int(trigger_vk)
    m["trigger_mods"] = int(trigger_mods)
    m["steps"] = [
        _mk_step(STEP_KEY_DOWN, vk=0x20),                  # Space 按下
        state_wait_step(STATE_GROUND, 1, 600),             # 等落地（无桥则跳过）
        _mk_step(STEP_KEY_UP, vk=0x20, delay_ms=25.0),     # 按住 25ms 后松开
        _mk_step(STEP_KEY_DOWN, vk=0x20, delay_ms=25.0),   # 间隔 25ms 重新按下 -> 起跳
        state_wait_step(STATE_GROUND, 0, 400),             # 等离地（无桥则跳过）
        _mk_step(STEP_KEY_UP, vk=0x20, delay_ms=25.0),     # 松开，下轮等落地
    ]
    return m


def build_quickscope_macro(trigger_vk: int = 0x76, trigger_mods: int = 0, mode: int = MODE_ONCE,
                           name: str = "瞬狙") -> dict:
    """瞬狙宏（精确节奏）：
        按下右键开镜 -> 4ms -> 松开右键 -> 立即按下左键开火 -> 1ms -> 松开左键
        -> 立即按 Q -> 1ms -> 松 Q -> 立即按 Q -> 1ms -> 松 Q -> 500ms 间隔。
    delay_ms 是“执行本步前”的延迟，因此 0 表示与上一步无间隔。
    mode 可选 MODE_ONCE（按下触发一次）/ MODE_HOLD（长按循环）/ MODE_TOGGLE（按下触发循环）。
    """
    m = new_macro_dict(name)
    m["mode"] = int(mode)
    m["trigger_vk"] = int(trigger_vk)
    m["trigger_mods"] = int(trigger_mods)
    m["steps"] = [
        _mk_step(STEP_MOUSE_DOWN, vk=2),                    # 按下右键（开镜）
        _mk_step(STEP_MOUSE_UP, vk=2, delay_ms=4.0),        # 4ms 后松开右键
        _mk_step(STEP_MOUSE_DOWN, vk=1),                    # 无间隔：按下左键（开火）
        _mk_step(STEP_MOUSE_UP, vk=1, delay_ms=1.0),        # 1ms 后松开左键
        _mk_step(STEP_KEY_DOWN, vk=0x51),                   # 无间隔：按下 Q
        _mk_step(STEP_KEY_UP, vk=0x51, delay_ms=1.0),       # 1ms 后松开 Q
        _mk_step(STEP_KEY_DOWN, vk=0x51),                   # 无间隔：再次按下 Q
        _mk_step(STEP_KEY_UP, vk=0x51, delay_ms=1.0),       # 1ms 后松开 Q
        _mk_step(STEP_DELAY, delay_ms=500.0),               # 500ms 间隔
    ]
    return m


def build_quickswitch_macro(trigger_vk: int = 0x75, trigger_mods: int = 0, name: str = "切枪循环（副武→主武）") -> dict:
    """按住触发键循环快速切枪：切副武器 -> 切回主武器；每段按住约 25ms、间隔约 25ms。"""
    m = new_macro_dict(name)
    m["mode"] = MODE_HOLD
    m["trigger_vk"] = int(trigger_vk)
    m["trigger_mods"] = int(trigger_mods)
    m["steps"] = [
        _mk_step(STEP_KEY_DOWN, vk=0x32),                 # 2 切副武器
        _mk_step(STEP_KEY_UP, vk=0x32, delay_ms=25.0),
        _mk_step(STEP_DELAY, delay_ms=25.0),
        _mk_step(STEP_KEY_DOWN, vk=0x31),                 # 1 切回主武器
        _mk_step(STEP_KEY_UP, vk=0x31, delay_ms=25.0),
        _mk_step(STEP_DELAY, delay_ms=25.0),
    ]
    return m


DEFAULT_CLOUD_PRESET_URL = (
    "https://api.github.com/repos/ColdMoonBUG/SSJJ-Tools/contents/assets/macro/presets?ref=main"
)


def default_config() -> dict:
    return {
        "version": 1,
        "target_process": "",
        "target_title": "",
        "stop_vk": 0x1B,  # Esc
        "stop_mods": 0,
        "record_mouse_move": False,
        "min_move_interval_ms": 20,
        "use_client_coords": True,
        "cloud_preset_url": DEFAULT_CLOUD_PRESET_URL,
        "macros": [],
    }


def _normalize_github_raw_url(url: str) -> str:
    """将 github.com/.../blob/... 链接自动转为 raw.githubusercontent.com 直链。"""
    u = (url or "").strip()
    if u.startswith("https://github.com/") and "/blob/" in u:
        rest = u[len("https://github.com/"):]
        parts = rest.split("/blob/", 1)
        if len(parts) == 2:
            return "https://raw.githubusercontent.com/" + parts[0] + "/" + parts[1]
    return u


def _normalize_macro_entry(m: dict, fallback_name: str = "云端预设") -> dict:
    out = new_macro_dict(str(m.get("name") or fallback_name))
    out["mode"] = int(m.get("mode") or 0)
    out["trigger_vk"] = int(m.get("trigger_vk") or 0)
    out["trigger_mods"] = int(m.get("trigger_mods") or 0)
    out["enabled"] = bool(m.get("enabled", True))
    out["steps"] = [dict(s) for s in (m.get("steps") or []) if isinstance(s, dict)]
    if m.get("description"):
        out["description"] = str(m.get("description"))
    return out


def parse_macro_payload(data, fallback_name: str = "云端预设") -> list[dict]:
    """兼容单宏、导出包装 (ssjj-macro-v1)、presets 列表或纯 JSON 数组。"""
    if isinstance(data, list):
        items = [x for x in data if isinstance(x, dict) and isinstance(x.get("steps"), list)]
        return [_normalize_macro_entry(x, f"{fallback_name} {i}") for i, x in enumerate(items, 1)]
    if isinstance(data, dict):
        if isinstance(data.get("presets"), list):
            return parse_macro_payload(data["presets"], fallback_name)
        if isinstance(data.get("macros"), list):
            return parse_macro_payload(data["macros"], fallback_name)
        if isinstance(data.get("macro"), dict) and isinstance(data["macro"].get("steps"), list):
            return [_normalize_macro_entry(data["macro"], fallback_name)]
        if isinstance(data.get("steps"), list):
            return [_normalize_macro_entry(data, fallback_name)]
    raise ValueError("JSON 中未找到有效的宏预设（需包含 steps 数组或 presets 列表）")


def _fetch_text_with_mirrors(raw_url: str, timeout: float = 12.0) -> tuple[bool, str, str]:
    import urllib.request

    candidates: list[str] = []
    if any(h in raw_url for h in ("github.com/", "raw.githubusercontent.com/", "api.github.com/")):
        try:
            try:
                import updater as _upd
            except ModuleNotFoundError:
                from toolbox import updater as _upd
            for _name, prefix in getattr(_upd, "CHINA_DOWNLOAD_MIRRORS", []):
                if prefix:
                    candidates.append(prefix.rstrip("/") + "/" + raw_url)
        except Exception:
            pass
    candidates.append(raw_url)

    last_err = ""
    for target in candidates:
        try:
            req = urllib.request.Request(target, headers={"User-Agent": "SSJJ-Toolbox/MacroSync"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if getattr(resp, "status", 200) >= 400:
                    last_err = f"HTTP {resp.status}"
                    continue
                return True, resp.read().decode("utf-8", errors="replace"), ""
        except Exception as exc:
            last_err = str(exc)
    return False, "", last_err or "网络不可达"


def fetch_cloud_presets(url: str = "", timeout: float = 12.0) -> tuple[bool, str, list[dict]]:
    """从 GitHub 目录（自动拉取全部 .json）或单个 JSON 地址拉取宏预设（优先国内加速镜像）。"""
    raw_url = _normalize_github_raw_url(url or DEFAULT_CLOUD_PRESET_URL)
    if not raw_url.startswith(("https://", "http://")):
        return False, "请输入有效的 http(s):// JSON 地址", []

    ok, body, err = _fetch_text_with_mirrors(raw_url, timeout=timeout)
    if not ok:
        return False, f"拉取云端预设失败：{err}", []
    try:
        data = json.loads(body)
        # GitHub Contents API 目录列表：自动拉取该目录下全部 .json 预设文件
        if isinstance(data, list) and data and all(isinstance(x, dict) and "download_url" in x for x in data):
            collected: list[dict] = []
            for entry in data:
                fname = str(entry.get("name") or "")
                dl = str(entry.get("download_url") or "")
                if not fname.lower().endswith(".json") or not dl:
                    continue
                ok_f, body_f, _err_f = _fetch_text_with_mirrors(dl, timeout=timeout)
                if not ok_f:
                    continue
                try:
                    sub = json.loads(body_f)
                    collected.extend(parse_macro_payload(sub, Path(fname).stem))
                except Exception:
                    continue
            if not collected:
                return False, "目录中未找到有效的 .json 预设文件", []
            return True, f"成功从 GitHub 目录拉取 {len(collected)} 个预设", collected

        presets = parse_macro_payload(data, Path(raw_url.split("?")[0]).stem or "云端预设")
        if not presets:
            return False, "已拉取 JSON，但其中没有有效预设", []
        return True, f"成功拉取 {len(presets)} 个云端预设", presets
    except Exception as exc:
        return False, f"解析云端预设失败：{exc}", []


class MacroStore:
    """JSON persistence for macro config & profiles."""

    def __init__(self, path: Path | None = None):
        self.path = path or default_storage_path()

    def load(self) -> dict:
        if not self.path.is_file():
            return default_config()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return default_config()
            cfg = default_config()
            cfg.update(data)
            if not isinstance(cfg.get("macros"), list):
                cfg["macros"] = []
            # Ensure runtime_id uniqueness
            used = set()
            for idx, m in enumerate(cfg["macros"], start=1):
                rid = int(m.get("runtime_id") or idx)
                while rid in used or rid <= 0:
                    rid += 1
                m["runtime_id"] = rid
                used.add(rid)
                if not m.get("uid"):
                    m["uid"] = uuid.uuid4().hex[:12]
            return cfg
        except Exception:
            return default_config()

    def save(self, cfg: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def export_macro(macro: dict, dest: Path) -> None:
        payload = {"format": "ssjj-macro-v1", "macro": macro}
        dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def import_macro(src: Path) -> dict:
        data = json.loads(src.read_text(encoding="utf-8"))
        presets = parse_macro_payload(data, src.stem)
        if not presets:
            raise ValueError("不是有效的按键宏 JSON 文件")
        return presets[0]


# Process-wide singleton for UI + shutdown hook
_CLIENT_SINGLETON: MacroEngineClient | None = None
_CLIENT_LOCK = threading.Lock()


def get_client() -> MacroEngineClient:
    global _CLIENT_SINGLETON
    with _CLIENT_LOCK:
        if _CLIENT_SINGLETON is None:
            _CLIENT_SINGLETON = MacroEngineClient()
        return _CLIENT_SINGLETON


def shutdown_client() -> None:
    global _CLIENT_SINGLETON
    with _CLIENT_LOCK:
        if _CLIENT_SINGLETON is not None:
            _CLIENT_SINGLETON.shutdown()
            _CLIENT_SINGLETON = None


atexit.register(shutdown_client)
