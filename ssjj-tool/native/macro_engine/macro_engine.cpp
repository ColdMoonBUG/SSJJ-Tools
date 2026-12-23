// macro_engine.cpp - Native Win32 low-level hook & high-precision SendInput macro engine DLL.
// Local input simulation only (no process memory read/write, no game data modification).

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <mmsystem.h>
#include <psapi.h>
#include <stdint.h>

#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <cwctype>
#include <deque>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

#pragma comment(lib, "user32.lib")
#pragma comment(lib, "psapi.lib")

namespace {

constexpr ULONG_PTR MACRO_EXTRA_TAG = static_cast<ULONG_PTR>(0x53534A4A4D414352ULL);

enum StepKind : uint32_t {
    STEP_KEY_DOWN     = 1,
    STEP_KEY_UP       = 2,
    STEP_MOUSE_MOVE   = 3,
    STEP_MOUSE_DOWN   = 4,
    STEP_MOUSE_UP     = 5,
    STEP_MOUSE_WHEEL  = 6,
    STEP_MOUSE_HWHEEL = 7,
    STEP_DELAY        = 8,
    STEP_WAIT_STATE   = 9,  // wait until a client runtime state matches (vk=state_id, x=expected, delay_ms=timeout)
};

enum StepFlags : uint32_t {
    FLAG_EXTENDED     = 1u << 0,
    FLAG_CLIENT_COORD = 1u << 1,
};

enum TriggerMode : uint32_t {
    MODE_ONCE   = 0,
    MODE_HOLD   = 1,
    MODE_TOGGLE = 2,
};

enum EventType : uint32_t {
    EVT_PLAY_STARTED   = 1,
    EVT_PLAY_FINISHED  = 2,
    EVT_PLAY_STOPPED   = 3,
    EVT_RECORD_STARTED = 4,
    EVT_RECORD_STOPPED = 5,
    EVT_SINK_STATE_CHANGED = 6,  // detail: 1 = input adapter connected, 0 = disconnected
};

enum ModMask : uint32_t {
    MOD_BIT_CTRL  = 1u << 0,
    MOD_BIT_SHIFT = 1u << 1,
    MOD_BIT_ALT   = 1u << 2,
    MOD_BIT_WIN   = 1u << 3,
};

#pragma pack(push, 1)
struct MacroStep {
    uint32_t kind;
    uint32_t vk;
    uint32_t scan;
    uint32_t flags;
    int32_t  x;
    int32_t  y;
    int32_t  wheel;
    double   delay_ms;
};

struct MacroBindingC {
    uint32_t id;
    uint32_t mode;
    uint32_t trigger_vk;
    uint32_t trigger_mods;
    uint32_t step_count;
    const MacroStep* steps;
};
#pragma pack(pop)

using MacroRecordCallback = void(__stdcall*)(const MacroStep* step, void* user_data);
using MacroEventCallback  = void(__stdcall*)(uint32_t event_type, uint32_t macro_id, uint32_t detail, void* user_data);

// ---- Pluggable input sink: a client-side input adapter may subscribe and receive
//      play-step events instead of (or in addition to) the global SendInput fallback.
struct InputSinkApi {
    int  (*is_active)();                                   // 1 while the sink is ready to receive
    void (*deliver_key)(int vk, int down);                 // virtual key down(1)/up(0)
    void (*deliver_mouse_move)(int x, int y, int client_relative);
    void (*deliver_mouse_btn)(int btn, int down);
    void (*deliver_mouse_wheel)(int delta, int horizontal);
};

// ---- Named-pipe transport to an in-process input adapter (same machine).
enum PipeMsg : uint8_t {
    MSG_DELIVER_KEY   = 0,
    MSG_MOUSE_MOVE    = 1,
    MSG_MOUSE_BTN     = 2,
    MSG_MOUSE_WHEEL   = 3,
    MSG_STATE_QUERY   = 4,  // toolbar -> peer: [id][state_id]
    MSG_STATE_RESP    = 5,  // peer -> toolbar: [id][state_id][value i32]
};

struct PipePeerState {
    std::wstring name = L"\\\\.\\pipe\\ssjj-macro-peer";
    std::mutex mtx;
    std::condition_variable cv;
    HANDLE pipe = INVALID_HANDLE_VALUE;
    HANDLE pipe_write = INVALID_HANDLE_VALUE;
    OVERLAPPED write_ov{};              // dedicated overlapped write state (hEvent owned by pipe thread)
    std::thread thread;
    std::atomic<bool> running{false};
    std::atomic<bool> connected{false};
    int resp_state_id = -1;
    int resp_value = 0;
    bool resp_ready = false;
    std::atomic<uint64_t> stat_in{0};   // messages received from the peer
    std::atomic<uint64_t> stat_out{0};  // messages sent to the peer
};

struct MacroDef {
    uint32_t id = 0;
    uint32_t mode = MODE_ONCE;
    uint32_t trigger_vk = 0;
    uint32_t trigger_mods = 0;
    std::vector<MacroStep> steps;
};

struct PlayCmd {
    uint32_t macro_id = 0;
    uint32_t mode = MODE_ONCE;
    std::vector<MacroStep> steps;
};

struct EngineEvent {
    uint32_t type = 0;
    uint32_t macro_id = 0;
    uint32_t detail = 0;
};

struct EngineState {
    std::atomic<bool> initialized{false};
    std::atomic<bool> shutting_down{false};
    std::atomic<bool> enabled{false};
    std::atomic<bool> recording{false};
    std::atomic<bool> playing{false};
    std::atomic<bool> stop_requested{false};
    std::atomic<bool> hold_active{false};
    std::atomic<uint32_t> active_macro_id{0};
    std::atomic<uint32_t> stop_vk{VK_ESCAPE};
    std::atomic<uint32_t> stop_mods{0};

    // Recording options
    std::atomic<bool> rec_mouse_move{true};
    std::atomic<int>  rec_min_move_ms{15};
    std::atomic<bool> rec_client_coords{true};
    LARGE_INTEGER qpc_freq{};
    std::atomic<int64_t> last_rec_tick{0};
    std::atomic<int64_t> last_move_tick{0};

    // Callbacks
    std::mutex cb_mutex;
    MacroRecordCallback rec_cb = nullptr;
    MacroEventCallback  evt_cb = nullptr;
    void* user_data = nullptr;

    // Target window filter (lowercase)
    std::mutex filter_mutex;
    std::wstring target_proc;
    std::wstring target_title;

    // Bindings
    std::mutex bind_mutex;
    std::unordered_map<uint32_t, MacroDef> bindings;

    // Toggle/hold tracking (hook thread only)
    uint32_t latched_trigger_vk = 0;
    uint32_t latched_macro_id = 0;
    bool trigger_key_down = false;

    // Playback queue
    std::mutex play_mutex;
    std::condition_variable play_cv;
    std::deque<PlayCmd> play_queue;

    // Event & record dispatcher queue (keeps LL hook fast)
    std::mutex disp_mutex;
    std::condition_variable disp_cv;
    std::deque<MacroStep> rec_queue;
    std::deque<EngineEvent> evt_queue;

    // Threads & hooks
    std::thread hook_thread;
    std::thread play_thread;
    std::thread disp_thread;
    std::atomic<DWORD> hook_tid{0};
    HHOOK kbd_hook = nullptr;
    HHOOK mouse_hook = nullptr;
    HANDLE hook_ready_evt = nullptr;

    // Client input sink / state query (play thread reads; set on other threads)
    std::mutex sink_mutex;
    InputSinkApi user_sink{};
    int (*state_query)(int) = nullptr;
    PipePeerState peer;
};

EngineState g;

std::wstring to_lower(std::wstring s) {
    std::transform(s.begin(), s.end(), s.begin(),
                   [](wchar_t c) { return static_cast<wchar_t>(std::towlower(c)); });
    return s;
}

uint32_t get_current_mods() {
    uint32_t m = 0;
    if (GetAsyncKeyState(VK_CONTROL) & 0x8000) m |= MOD_BIT_CTRL;
    if (GetAsyncKeyState(VK_SHIFT)   & 0x8000) m |= MOD_BIT_SHIFT;
    if (GetAsyncKeyState(VK_MENU)    & 0x8000) m |= MOD_BIT_ALT;
    if ((GetAsyncKeyState(VK_LWIN) & 0x8000) || (GetAsyncKeyState(VK_RWIN) & 0x8000)) {
        m |= MOD_BIT_WIN;
    }
    return m;
}

bool is_modifier_vk(uint32_t vk) {
    return vk == VK_CONTROL || vk == VK_LCONTROL || vk == VK_RCONTROL ||
           vk == VK_SHIFT   || vk == VK_LSHIFT   || vk == VK_RSHIFT   ||
           vk == VK_MENU    || vk == VK_LMENU    || vk == VK_RMENU    ||
           vk == VK_LWIN    || vk == VK_RWIN;
}

bool is_extended_vk(uint32_t vk) {
    switch (vk) {
        case VK_INSERT: case VK_DELETE: case VK_HOME: case VK_END:
        case VK_PRIOR:  case VK_NEXT:   case VK_LEFT: case VK_RIGHT:
        case VK_UP:     case VK_DOWN:   case VK_NUMLOCK: case VK_CANCEL:
        case VK_SNAPSHOT: case VK_DIVIDE: case VK_RCONTROL: case VK_RMENU:
            return true;
        default:
            return false;
    }
}

void push_event(uint32_t type, uint32_t macro_id, uint32_t detail = 0) {
    {
        std::lock_guard<std::mutex> lk(g.disp_mutex);
        g.evt_queue.push_back(EngineEvent{type, macro_id, detail});
    }
    g.disp_cv.notify_one();
}

void push_rec_step(const MacroStep& step) {
    {
        std::lock_guard<std::mutex> lk(g.disp_mutex);
        g.rec_queue.push_back(step);
    }
    g.disp_cv.notify_one();
}

double compute_delta_ms(int64_t now_tick) {
    int64_t prev = g.last_rec_tick.exchange(now_tick);
    if (prev <= 0 || g.qpc_freq.QuadPart <= 0) {
        return 0.0;
    }
    double ms = (static_cast<double>(now_tick - prev) * 1000.0) /
                static_cast<double>(g.qpc_freq.QuadPart);
    if (ms < 0.0) ms = 0.0;
    return ms;
}

bool matches_target_window(HWND hwnd) {
    std::wstring proc_filter;
    std::wstring title_filter;
    {
        std::lock_guard<std::mutex> lk(g.filter_mutex);
        proc_filter = g.target_proc;
        title_filter = g.target_title;
    }
    if (proc_filter.empty() && title_filter.empty()) {
        return true;
    }
    if (!hwnd) return false;

    if (!title_filter.empty()) {
        wchar_t buf[512] = {};
        GetWindowTextW(hwnd, buf, 511);
        std::wstring title = to_lower(buf);
        if (title.find(title_filter) == std::wstring::npos) {
            return false;
        }
    }

    if (!proc_filter.empty()) {
        DWORD pid = 0;
        GetWindowThreadProcessId(hwnd, &pid);
        if (pid == 0) return false;
        HANDLE h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
        if (!h) return false;
        wchar_t path[MAX_PATH] = {};
        DWORD sz = MAX_PATH;
        BOOL ok = QueryFullProcessImageNameW(h, 0, path, &sz);
        CloseHandle(h);
        if (!ok) return false;
        std::wstring full = to_lower(path);
        auto pos = full.find_last_of(L"\\/");
        std::wstring base = (pos != std::wstring::npos) ? full.substr(pos + 1) : full;
        if (base.find(proc_filter) == std::wstring::npos &&
            full.find(proc_filter) == std::wstring::npos) {
            return false;
        }
    }
    return true;
}

void enqueue_play(const MacroDef& def) {
    PlayCmd cmd;
    cmd.macro_id = def.id;
    cmd.mode = def.mode;
    cmd.steps = def.steps;
    {
        std::lock_guard<std::mutex> lk(g.play_mutex);
        g.play_queue.push_back(std::move(cmd));
    }
    g.play_cv.notify_one();
}

void request_stop_all(uint32_t reason_detail) {
    g.hold_active.store(false);
    g.stop_requested.store(true);
    {
        std::lock_guard<std::mutex> lk(g.play_mutex);
        g.play_queue.clear();
    }
    g.play_cv.notify_one();
    (void)reason_detail;
}

bool match_hotkey(uint32_t vk, uint32_t mods, uint32_t target_vk, uint32_t target_mods) {
    if (target_vk == 0 || vk != target_vk) return false;
    if (is_modifier_vk(target_vk)) {
        return true;
    }
    return (mods & target_mods) == target_mods && ((mods & ~target_mods) == 0);
}

bool find_binding_for_trigger(uint32_t vk, uint32_t mods, MacroDef& out) {
    std::lock_guard<std::mutex> lk(g.bind_mutex);
    for (const auto& kv : g.bindings) {
        const auto& def = kv.second;
        if (match_hotkey(vk, mods, def.trigger_vk, def.trigger_mods)) {
            out = def;
            return true;
        }
    }
    return false;
}

void make_record_point(POINT screen_pt, int32_t& out_x, int32_t& out_y, uint32_t& out_flags) {
    if (g.rec_client_coords.load()) {
        HWND fg = GetForegroundWindow();
        if (fg) {
            POINT cpt = screen_pt;
            if (ScreenToClient(fg, &cpt)) {
                out_x = cpt.x;
                out_y = cpt.y;
                out_flags |= FLAG_CLIENT_COORD;
                return;
            }
        }
    }
    out_x = screen_pt.x;
    out_y = screen_pt.y;
}

bool handle_trigger_event(uint32_t vk, bool is_down) {
    if (!g.enabled.load() || g.recording.load()) {
        return false;
    }

    uint32_t mods = get_current_mods();

    // Emergency stop hotkey works anytime while playing (or queued).
    if (is_down && g.playing.load()) {
        if (match_hotkey(vk, mods, g.stop_vk.load(), g.stop_mods.load())) {
            request_stop_all(1);
            return false; // let emergency key pass or not? keep non-destructive for Esc
        }
    }

    // Handle release for the latched trigger.
    // MODE_HOLD: releasing stops the loop. MODE_TOGGLE: one press must keep looping until
    // pressed again, so hold_active must NOT be cleared here (second press stops it below).
    if (!is_down && g.trigger_key_down && vk == g.latched_trigger_vk) {
        bool latch_is_toggle = false;
        {
            std::lock_guard<std::mutex> lk(g.bind_mutex);
            auto it = g.bindings.find(g.latched_macro_id);
            if (it != g.bindings.end()) {
                latch_is_toggle = (it->second.mode == MODE_TOGGLE);
            }
        }
        g.trigger_key_down = false;
        if (!latch_is_toggle) {
            g.hold_active.store(false);
        }
        g.latched_trigger_vk = 0;
        return true; // swallow matching key-up too
    }

    if (!is_down) {
        return false;
    }

    if (!matches_target_window(GetForegroundWindow())) {
        return false;
    }

    MacroDef def;
    if (!find_binding_for_trigger(vk, mods, def)) {
        return false;
    }

    // Avoid key auto-repeat re-firing while trigger is held.
    if (g.trigger_key_down && vk == g.latched_trigger_vk) {
        return true;
    }

    if (def.mode == MODE_TOGGLE) {
        if (g.playing.load() && g.active_macro_id.load() == def.id) {
            request_stop_all(2);
        } else {
            g.stop_requested.store(false);
            g.hold_active.store(true);
            enqueue_play(def);
        }
        g.trigger_key_down = true;
        g.latched_trigger_vk = vk;
        g.latched_macro_id = def.id;
        return true;
    }

    if (def.mode == MODE_HOLD) {
        g.stop_requested.store(false);
        g.hold_active.store(true);
        g.trigger_key_down = true;
        g.latched_trigger_vk = vk;
        g.latched_macro_id = def.id;
        enqueue_play(def);
        return true;
    }

    // MODE_ONCE
    if (!g.playing.load()) {
        g.stop_requested.store(false);
        g.hold_active.store(false);
        enqueue_play(def);
    }
    g.trigger_key_down = true;
    g.latched_trigger_vk = vk;
    g.latched_macro_id = def.id;
    return true;
}

LRESULT CALLBACK ll_keyboard_proc(int nCode, WPARAM wParam, LPARAM lParam) {
    if (nCode == HC_ACTION && lParam != 0) {
        auto* kb = reinterpret_cast<KBDLLHOOKSTRUCT*>(lParam);
        // Ignore our own injected events.
        if (kb->dwExtraInfo == MACRO_EXTRA_TAG) {
            return CallNextHookEx(g.kbd_hook, nCode, wParam, lParam);
        }
        bool is_down = (wParam == WM_KEYDOWN || wParam == WM_SYSKEYDOWN);
        bool is_up   = (wParam == WM_KEYUP   || wParam == WM_SYSKEYUP);
        if (is_down || is_up) {
            if (g.recording.load()) {
                LARGE_INTEGER now;
                QueryPerformanceCounter(&now);
                MacroStep st{};
                st.kind = is_down ? STEP_KEY_DOWN : STEP_KEY_UP;
                st.vk = kb->vkCode;
                st.scan = kb->scanCode;
                st.flags = (kb->flags & LLKHF_EXTENDED) ? FLAG_EXTENDED : 0;
                st.delay_ms = compute_delta_ms(now.QuadPart);
                push_rec_step(st);
            } else if (handle_trigger_event(kb->vkCode, is_down)) {
                return 1; // swallow trigger key
            }
        }
    }
    return CallNextHookEx(g.kbd_hook, nCode, wParam, lParam);
}

LRESULT CALLBACK ll_mouse_proc(int nCode, WPARAM wParam, LPARAM lParam) {
    if (nCode == HC_ACTION && lParam != 0) {
        auto* ms = reinterpret_cast<MSLLHOOKSTRUCT*>(lParam);
        if (ms->dwExtraInfo == MACRO_EXTRA_TAG) {
            return CallNextHookEx(g.mouse_hook, nCode, wParam, lParam);
        }

        // Check mouse button triggers when not recording.
        if (!g.recording.load() && g.enabled.load()) {
            uint32_t btn_vk = 0;
            bool is_down = false;
            bool is_up = false;
            if (wParam == WM_MBUTTONDOWN) { btn_vk = VK_MBUTTON; is_down = true; }
            else if (wParam == WM_MBUTTONUP) { btn_vk = VK_MBUTTON; is_up = true; }
            else if (wParam == WM_XBUTTONDOWN) {
                btn_vk = (HIWORD(ms->mouseData) == XBUTTON1) ? VK_XBUTTON1 : VK_XBUTTON2;
                is_down = true;
            } else if (wParam == WM_XBUTTONUP) {
                btn_vk = (HIWORD(ms->mouseData) == XBUTTON1) ? VK_XBUTTON1 : VK_XBUTTON2;
                is_up = true;
            }
            if (btn_vk != 0 && handle_trigger_event(btn_vk, is_down)) {
                return 1;
            }
        }

        if (g.recording.load()) {
            LARGE_INTEGER now;
            QueryPerformanceCounter(&now);
            MacroStep st{};
            bool emit = true;
            switch (wParam) {
                case WM_MOUSEMOVE: {
                    if (!g.rec_mouse_move.load()) { emit = false; break; }
                    int min_ms = g.rec_min_move_ms.load();
                    int64_t prev = g.last_move_tick.load();
                    if (prev > 0 && g.qpc_freq.QuadPart > 0) {
                        double dt = (static_cast<double>(now.QuadPart - prev) * 1000.0) /
                                    static_cast<double>(g.qpc_freq.QuadPart);
                        if (dt < static_cast<double>(min_ms)) { emit = false; break; }
                    }
                    g.last_move_tick.store(now.QuadPart);
                    st.kind = STEP_MOUSE_MOVE;
                    make_record_point(ms->pt, st.x, st.y, st.flags);
                    break;
                }
                case WM_LBUTTONDOWN: st.kind = STEP_MOUSE_DOWN; st.vk = 1; make_record_point(ms->pt, st.x, st.y, st.flags); break;
                case WM_LBUTTONUP:   st.kind = STEP_MOUSE_UP;   st.vk = 1; make_record_point(ms->pt, st.x, st.y, st.flags); break;
                case WM_RBUTTONDOWN: st.kind = STEP_MOUSE_DOWN; st.vk = 2; make_record_point(ms->pt, st.x, st.y, st.flags); break;
                case WM_RBUTTONUP:   st.kind = STEP_MOUSE_UP;   st.vk = 2; make_record_point(ms->pt, st.x, st.y, st.flags); break;
                case WM_MBUTTONDOWN: st.kind = STEP_MOUSE_DOWN; st.vk = 3; make_record_point(ms->pt, st.x, st.y, st.flags); break;
                case WM_MBUTTONUP:   st.kind = STEP_MOUSE_UP;   st.vk = 3; make_record_point(ms->pt, st.x, st.y, st.flags); break;
                case WM_XBUTTONDOWN:
                    st.kind = STEP_MOUSE_DOWN;
                    st.vk = (HIWORD(ms->mouseData) == XBUTTON1) ? 4 : 5;
                    make_record_point(ms->pt, st.x, st.y, st.flags);
                    break;
                case WM_XBUTTONUP:
                    st.kind = STEP_MOUSE_UP;
                    st.vk = (HIWORD(ms->mouseData) == XBUTTON1) ? 4 : 5;
                    make_record_point(ms->pt, st.x, st.y, st.flags);
                    break;
                case WM_MOUSEWHEEL:
                    st.kind = STEP_MOUSE_WHEEL;
                    st.wheel = static_cast<int16_t>(HIWORD(ms->mouseData));
                    make_record_point(ms->pt, st.x, st.y, st.flags);
                    break;
                case WM_MOUSEHWHEEL:
                    st.kind = STEP_MOUSE_HWHEEL;
                    st.wheel = static_cast<int16_t>(HIWORD(ms->mouseData));
                    make_record_point(ms->pt, st.x, st.y, st.flags);
                    break;
                default:
                    emit = false;
                    break;
            }
            if (emit) {
                st.delay_ms = compute_delta_ms(now.QuadPart);
                push_rec_step(st);
            }
        }
    }
    return CallNextHookEx(g.mouse_hook, nCode, wParam, lParam);
}

void sleep_precise_ms(double ms, std::atomic<bool>& stop_flag) {
    if (ms <= 0.0 || stop_flag.load() || g.shutting_down.load()) return;
    if (g.qpc_freq.QuadPart <= 0) {
        Sleep(static_cast<DWORD>(ms));
        return;
    }
    LARGE_INTEGER start, now;
    QueryPerformanceCounter(&start);
    double target_ticks = (ms * static_cast<double>(g.qpc_freq.QuadPart)) / 1000.0;
    int64_t end_tick = start.QuadPart + static_cast<int64_t>(target_ticks);

    while (!stop_flag.load() && !g.shutting_down.load()) {
        QueryPerformanceCounter(&now);
        double remain_ms = (static_cast<double>(end_tick - now.QuadPart) * 1000.0) /
                           static_cast<double>(g.qpc_freq.QuadPart);
        if (remain_ms <= 0.0) break;
        if (remain_ms > 3.0) {
            Sleep(1);
        } else {
            YieldProcessor();
        }
    }
}

void send_key(uint32_t vk, uint32_t scan, bool extended, bool is_up) {
    INPUT in{};
    in.type = INPUT_KEYBOARD;
    uint32_t vsc = scan;
    if (vsc == 0 && vk != 0) {
        vsc = MapVirtualKeyW(vk, MAPVK_VK_TO_VSC);
    }
    if (vsc != 0) {
        in.ki.wVk = 0;
        in.ki.wScan = static_cast<WORD>(vsc);
        in.ki.dwFlags = KEYEVENTF_SCANCODE;
    } else {
        in.ki.wVk = static_cast<WORD>(vk);
        in.ki.wScan = 0;
        in.ki.dwFlags = 0;
    }
    if (extended || is_extended_vk(vk)) {
        in.ki.dwFlags |= KEYEVENTF_EXTENDEDKEY;
    }
    if (is_up) {
        in.ki.dwFlags |= KEYEVENTF_KEYUP;
    }
    in.ki.dwExtraInfo = MACRO_EXTRA_TAG;
    SendInput(1, &in, sizeof(INPUT));
}

void send_mouse_move(int32_t x, int32_t y, bool client_relative) {
    POINT pt{x, y};
    if (client_relative) {
        HWND fg = GetForegroundWindow();
        if (fg) {
            ClientToScreen(fg, &pt);
        }
    }
    int vx = GetSystemMetrics(SM_XVIRTUALSCREEN);
    int vy = GetSystemMetrics(SM_YVIRTUALSCREEN);
    int vw = GetSystemMetrics(SM_CXVIRTUALSCREEN);
    int vh = GetSystemMetrics(SM_CYVIRTUALSCREEN);
    if (vw <= 1) vw = GetSystemMetrics(SM_CXSCREEN);
    if (vh <= 1) vh = GetSystemMetrics(SM_CYSCREEN);

    LONG nx = static_cast<LONG>(((static_cast<double>(pt.x - vx)) * 65535.0) / std::max(1, vw - 1));
    LONG ny = static_cast<LONG>(((static_cast<double>(pt.y - vy)) * 65535.0) / std::max(1, vh - 1));
    if (nx < 0) nx = 0; else if (nx > 65535) nx = 65535;
    if (ny < 0) ny = 0; else if (ny > 65535) ny = 65535;

    INPUT in{};
    in.type = INPUT_MOUSE;
    in.mi.dx = nx;
    in.mi.dy = ny;
    in.mi.dwFlags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK;
    in.mi.dwExtraInfo = MACRO_EXTRA_TAG;
    SendInput(1, &in, sizeof(INPUT));
}

void send_mouse_btn(uint32_t btn, bool is_up) {
    INPUT in{};
    in.type = INPUT_MOUSE;
    in.mi.dwExtraInfo = MACRO_EXTRA_TAG;
    switch (btn) {
        case 1: in.mi.dwFlags = is_up ? MOUSEEVENTF_LEFTUP   : MOUSEEVENTF_LEFTDOWN;   break;
        case 2: in.mi.dwFlags = is_up ? MOUSEEVENTF_RIGHTUP  : MOUSEEVENTF_RIGHTDOWN;  break;
        case 3: in.mi.dwFlags = is_up ? MOUSEEVENTF_MIDDLEUP : MOUSEEVENTF_MIDDLEDOWN; break;
        case 4: in.mi.dwFlags = is_up ? MOUSEEVENTF_XUP      : MOUSEEVENTF_XDOWN; in.mi.mouseData = XBUTTON1; break;
        case 5: in.mi.dwFlags = is_up ? MOUSEEVENTF_XUP      : MOUSEEVENTF_XDOWN; in.mi.mouseData = XBUTTON2; break;
        default: return;
    }
    SendInput(1, &in, sizeof(INPUT));
}

void send_mouse_wheel(int32_t delta, bool horizontal) {
    INPUT in{};
    in.type = INPUT_MOUSE;
    in.mi.dwFlags = horizontal ? MOUSEEVENTF_HWHEEL : MOUSEEVENTF_WHEEL;
    in.mi.mouseData = static_cast<DWORD>(delta);
    in.mi.dwExtraInfo = MACRO_EXTRA_TAG;
    SendInput(1, &in, sizeof(INPUT));
}

// forward declarations for the input-sink router (definitions below)
void deliver_key(uint32_t vk, uint32_t scan, bool extended, bool is_up);
void deliver_mouse_move(int32_t x, int32_t y, bool client_relative);
void deliver_mouse_btn(uint32_t btn, bool is_up);
void deliver_mouse_wheel(int32_t delta, bool horizontal);

void release_held(std::unordered_map<uint32_t, std::pair<uint32_t, bool>>& held_keys,
                  uint32_t& held_mouse_mask) {
    for (const auto& kv : held_keys) {
        deliver_key(kv.first, kv.second.first, kv.second.second, true);
    }
    held_keys.clear();
    for (uint32_t b = 1; b <= 5; ++b) {
        if (held_mouse_mask & (1u << b)) {
            deliver_mouse_btn(b, true);
        }
    }
    held_mouse_mask = 0;
}

// =========================== input sink & state wait ===========================
// Router: client adapter sink (explicit / named-pipe) first, SendInput as fallback.

double now_ms() {
    if (g.qpc_freq.QuadPart <= 0) {
        return static_cast<double>(GetTickCount64());
    }
    LARGE_INTEGER c;
    QueryPerformanceCounter(&c);
    return (static_cast<double>(c.QuadPart) * 1000.0) / static_cast<double>(g.qpc_freq.QuadPart);
}

// forward declarations (definitions below)
int  pipe_sink_active();
void pipe_sink_deliver_key(int vk, int down);
void pipe_sink_deliver_mouse_move(int x, int y, int client_relative);
void pipe_sink_deliver_mouse_btn(int btn, int down);
void pipe_sink_deliver_mouse_wheel(int delta, int horizontal);
void notify_sink_status_changed();

InputSinkApi snapshot_sink() {
    InputSinkApi user{};
    {
        std::lock_guard<std::mutex> lk(g.sink_mutex);
        user = g.user_sink;
    }
    // Call the user callback outside sink_mutex: it may re-enter the engine.
    if (user.is_active && user.is_active()) {
        return user;
    }
    if (g.peer.connected.load()) {
        InputSinkApi pipe_api;
        pipe_api.is_active = pipe_sink_active;
        pipe_api.deliver_key = pipe_sink_deliver_key;
        pipe_api.deliver_mouse_move = pipe_sink_deliver_mouse_move;
        pipe_api.deliver_mouse_btn = pipe_sink_deliver_mouse_btn;
        pipe_api.deliver_mouse_wheel = pipe_sink_deliver_mouse_wheel;
        return pipe_api;
    }
    return InputSinkApi{};
}

void deliver_key(uint32_t vk, uint32_t scan, bool extended, bool is_up) {
    InputSinkApi s = snapshot_sink();
    if (s.is_active && s.is_active() && s.deliver_key) {
        s.deliver_key(static_cast<int>(vk), is_up ? 1 : 0);
        return;
    }
    send_key(vk, scan, extended, is_up);
}

void deliver_mouse_move(int32_t x, int32_t y, bool client_relative) {
    InputSinkApi s = snapshot_sink();
    if (s.is_active && s.is_active() && s.deliver_mouse_move) {
        s.deliver_mouse_move(x, y, client_relative ? 1 : 0);
        return;
    }
    send_mouse_move(x, y, client_relative);
}

void deliver_mouse_btn(uint32_t btn, bool is_up) {
    InputSinkApi s = snapshot_sink();
    if (s.is_active && s.is_active() && s.deliver_mouse_btn) {
        s.deliver_mouse_btn(static_cast<int>(btn), is_up ? 1 : 0);
        return;
    }
    send_mouse_btn(btn, is_up);
}

void deliver_mouse_wheel(int32_t delta, bool horizontal) {
    InputSinkApi s = snapshot_sink();
    if (s.is_active && s.is_active() && s.deliver_mouse_wheel) {
        s.deliver_mouse_wheel(delta, horizontal ? 1 : 0);
        return;
    }
    send_mouse_wheel(delta, horizontal);
}

bool pipe_write_bytes(const uint8_t* buf, DWORD len) {
    std::lock_guard<std::mutex> lk(g.peer.mtx);
    HANDLE h = g.peer.pipe_write;
    if (h == INVALID_HANDLE_VALUE || !g.peer.write_ov.hEvent) {
        return false;
    }
    // The pipe handle was opened with FILE_FLAG_OVERLAPPED, so every ReadFile/WriteFile
    // must carry a valid OVERLAPPED (passing nullptr is undefined per MSDN).
    OVERLAPPED& ov = g.peer.write_ov;
    ResetEvent(ov.hEvent);
    ov.Internal = 0;
    ov.InternalHigh = 0;
    ov.Offset = 0;
    ov.OffsetHigh = 0;
    DWORD written = 0;
    BOOL ok = WriteFile(h, buf, len, &written, &ov);
    if (!ok) {
        DWORD e = GetLastError();
        if (e == ERROR_IO_PENDING) {
            DWORD wr = WaitForSingleObject(ov.hEvent, 250);
            if (wr != WAIT_OBJECT_0 || !GetOverlappedResult(h, &ov, &written, FALSE)) {
                CancelIoEx(h, &ov);
                g.peer.connected.store(false);   // peer stalled/gone: fall back to SendInput
                return false;
            }
        } else {
            g.peer.connected.store(false);
            return false;
        }
    }
    if (written != len) {
        g.peer.connected.store(false);
        return false;
    }
    return true;
}

bool pipe_read_exact(HANDLE h, void* buf, DWORD len) {
    OVERLAPPED ov{};
    ov.hEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    if (!ov.hEvent) {
        return false;
    }
    DWORD got = 0;
    BOOL ok = ReadFile(h, buf, len, &got, &ov);
    if (!ok) {
        DWORD e = GetLastError();
        if (e == ERROR_IO_PENDING) {
            if (WaitForSingleObject(ov.hEvent, 1000) == WAIT_OBJECT_0) {
                ok = GetOverlappedResult(h, &ov, &got, FALSE);
            }
        }
    }
    if (!ok) {
        CancelIoEx(h, &ov);
    }
    CloseHandle(ov.hEvent);
    return ok && got == len;
}

int pipe_sink_active() {
    return g.peer.connected.load() ? 1 : 0;
}

void pipe_sink_deliver_key(int vk, int down) {
    uint8_t buf[3] = {MSG_DELIVER_KEY, static_cast<uint8_t>(down ? 1 : 0), static_cast<uint8_t>(vk & 0xFF)};
    if (pipe_write_bytes(buf, sizeof(buf))) {
        g.peer.stat_out.fetch_add(1);
    }
}

void pipe_sink_deliver_mouse_move(int x, int y, int client_relative) {
    uint8_t buf[10] = {MSG_MOUSE_MOVE};
    int32_t xx = x, yy = y;
    memcpy(buf + 1, &xx, 4);
    memcpy(buf + 5, &yy, 4);
    buf[9] = static_cast<uint8_t>(client_relative ? 1 : 0);
    if (pipe_write_bytes(buf, sizeof(buf))) {
        g.peer.stat_out.fetch_add(1);
    }
}

void pipe_sink_deliver_mouse_btn(int btn, int down) {
    uint8_t buf[3] = {MSG_MOUSE_BTN, static_cast<uint8_t>(down ? 1 : 0), static_cast<uint8_t>(btn & 0xFF)};
    if (pipe_write_bytes(buf, sizeof(buf))) {
        g.peer.stat_out.fetch_add(1);
    }
}

void pipe_sink_deliver_mouse_wheel(int delta, int horizontal) {
    uint8_t buf[6] = {MSG_MOUSE_WHEEL};
    int32_t dd = delta;
    memcpy(buf + 1, &dd, 4);
    buf[5] = static_cast<uint8_t>(horizontal ? 1 : 0);
    if (pipe_write_bytes(buf, sizeof(buf))) {
        g.peer.stat_out.fetch_add(1);
    }
}

int pipe_state_query(int state_id) {
    if (!g.peer.connected.load()) {
        return -1;
    }
    {
        // Drop any late response from a previously timed-out query so it cannot be
        // mistaken for the answer to this one.
        std::lock_guard<std::mutex> lk(g.peer.mtx);
        g.peer.resp_ready = false;
        g.peer.resp_state_id = -1;
    }
    uint8_t buf[2] = {MSG_STATE_QUERY, static_cast<uint8_t>(state_id & 0xFF)};
    if (!pipe_write_bytes(buf, sizeof(buf))) {
        return -1;
    }
    std::unique_lock<std::mutex> lk(g.peer.mtx);
    bool got = g.peer.cv.wait_for(lk, std::chrono::milliseconds(120),
                                  [&] { return g.peer.resp_ready && g.peer.resp_state_id == state_id; });
    if (!got) {
        return -1;
    }
    int value = g.peer.resp_value;
    g.peer.resp_ready = false;
    return value;
}

bool has_state_source() {
    if (g.peer.connected.load()) {
        return true;
    }
    std::lock_guard<std::mutex> lk(g.sink_mutex);
    return g.state_query != nullptr;
}

int query_client_state(int state_id) {
    int (*q)(int) = nullptr;
    {
        std::lock_guard<std::mutex> lk(g.sink_mutex);
        q = g.state_query;
    }
    if (q) {
        return q(state_id);
    }
    return pipe_state_query(state_id);
}

void pipe_read_loop(HANDLE h) {
    OVERLAPPED ov{};
    ov.hEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    if (!ov.hEvent) {
        return;
    }
    uint8_t type = 0;
    bool broken = false;
    while (!broken && g.peer.running.load() && g.peer.connected.load()) {
        ResetEvent(ov.hEvent);
        ov.Internal = 0;
        ov.InternalHigh = 0;
        DWORD got = 0;
        BOOL r = ReadFile(h, &type, 1, &got, &ov);
        if (!r) {
            DWORD e = GetLastError();
            if (e != ERROR_IO_PENDING) {
                break;
            }
            // Keep this single read pending across poll timeouts; never re-issue ReadFile
            // with an OVERLAPPED that is still in flight.
            for (;;) {
                DWORD wr = WaitForSingleObject(ov.hEvent, 100);
                if (wr == WAIT_OBJECT_0) {
                    if (!GetOverlappedResult(h, &ov, &got, FALSE)) {
                        broken = true;
                    }
                    break;
                }
                if (wr != WAIT_TIMEOUT) {
                    broken = true;
                    break;
                }
                if (!g.peer.running.load() || !g.peer.connected.load()) {
                    CancelIoEx(h, &ov);
                    GetOverlappedResult(h, &ov, &got, TRUE);
                    broken = true;
                    break;
                }
            }
            if (broken || got != 1) {
                break;
            }
        }
        if (got != 1) {
            break;
        }
        bool ok = true;
        switch (type) {
            case MSG_STATE_RESP: {
                uint8_t sid = 0;
                int32_t val = 0;
                if (!pipe_read_exact(h, &sid, 1) || !pipe_read_exact(h, &val, 4)) {
                    ok = false;
                    break;
                }
                {
                    std::lock_guard<std::mutex> lk(g.peer.mtx);
                    g.peer.resp_state_id = sid;
                    g.peer.resp_value = val;
                    g.peer.resp_ready = true;
                }
                g.peer.cv.notify_all();
                g.peer.stat_in.fetch_add(1);
                break;
            }
            default:
                // No other inbound message is expected from the input adapter.
                break;
        }
        if (!ok) {
            break;
        }
    }
    CloseHandle(ov.hEvent);
}

void pipe_server_main() {
    while (g.peer.running.load()) {
        HANDLE h = CreateNamedPipeW(
            g.peer.name.c_str(),
            PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED,
            PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
            PIPE_UNLIMITED_INSTANCES, 4096, 4096, 0, nullptr);
        if (h == INVALID_HANDLE_VALUE) {
            // Name collision / transient failure: retry instead of silently dying while
            // `running` stays true (which would leave bridge_connected false forever).
            if (!g.peer.running.load()) {
                break;
            }
            Sleep(200);
            continue;
        }

        // Wait (with 100ms polls so shutdown can interrupt) for the adapter to connect.
        {
            OVERLAPPED ov{};
            ov.hEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
            bool connected = false;
            for (;;) {
                ResetEvent(ov.hEvent);
                if (ConnectNamedPipe(h, &ov)) {
                    connected = true;
                    break;
                }
                DWORD e = GetLastError();
                if (e == ERROR_PIPE_CONNECTED) {
                    connected = true;
                    break;
                }
                if (e != ERROR_IO_PENDING) {
                    break;
                }
                DWORD wr = WaitForSingleObject(ov.hEvent, 100);
                if (wr == WAIT_OBJECT_0) {
                    DWORD n = 0;
                    connected = GetOverlappedResult(h, &ov, &n, FALSE) != FALSE;
                    break;
                }
                if (!g.peer.running.load()) {
                    CancelIoEx(h, &ov);
                    DWORD n = 0;
                    GetOverlappedResult(h, &ov, &n, TRUE);
                    break;
                }
            }
            CloseHandle(ov.hEvent);
            if (!connected) {
                CloseHandle(h);
                continue;
            }
        }

        if (!g.peer.running.load()) {
            CloseHandle(h);
            break;
        }

        HANDLE write_h = INVALID_HANDLE_VALUE;
        if (!DuplicateHandle(GetCurrentProcess(), h, GetCurrentProcess(),
                             &write_h, 0, FALSE, DUPLICATE_SAME_ACCESS)) {
            CloseHandle(h);
            continue;
        }
        {
            std::lock_guard<std::mutex> lk(g.peer.mtx);
            g.peer.pipe = h;
            g.peer.pipe_write = write_h;
            g.peer.write_ov = OVERLAPPED{};
            g.peer.write_ov.hEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
            g.peer.resp_ready = false;
            g.peer.connected.store(true);
        }
        notify_sink_status_changed();
        pipe_read_loop(h);
        g.peer.connected.store(false);
        notify_sink_status_changed();
        {
            std::lock_guard<std::mutex> lk(g.peer.mtx);
            if (g.peer.pipe == h) {
                g.peer.pipe = INVALID_HANDLE_VALUE;
            }
            if (g.peer.pipe_write == write_h) {
                g.peer.pipe_write = INVALID_HANDLE_VALUE;
            }
            if (g.peer.write_ov.hEvent) {
                CloseHandle(g.peer.write_ov.hEvent);
                g.peer.write_ov = OVERLAPPED{};
            }
            g.peer.resp_ready = false;
        }
        CloseHandle(write_h);
        CloseHandle(h);
    }
}

void notify_sink_status_changed() {
    // detail: 1 = input adapter connected, 0 = disconnected
    push_event(EVT_SINK_STATE_CHANGED, 0, g.peer.connected.load() ? 1 : 0);
}

void hook_thread_main() {
    MSG msg;
    PeekMessageW(&msg, nullptr, WM_USER, WM_USER, PM_NOREMOVE);
    g.hook_tid.store(GetCurrentThreadId());

    HMODULE hMod = GetModuleHandleW(nullptr);
    g.kbd_hook = SetWindowsHookExW(WH_KEYBOARD_LL, ll_keyboard_proc, hMod, 0);
    g.mouse_hook = SetWindowsHookExW(WH_MOUSE_LL, ll_mouse_proc, hMod, 0);

    if (g.hook_ready_evt) {
        SetEvent(g.hook_ready_evt);
    }

    while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
        if (g.shutting_down.load()) break;
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }

    if (g.kbd_hook) { UnhookWindowsHookEx(g.kbd_hook); g.kbd_hook = nullptr; }
    if (g.mouse_hook) { UnhookWindowsHookEx(g.mouse_hook); g.mouse_hook = nullptr; }
    g.hook_tid.store(0);
}

void play_thread_main() {
    timeBeginPeriod(1);
    while (!g.shutting_down.load()) {
        PlayCmd cmd;
        {
            std::unique_lock<std::mutex> lk(g.play_mutex);
            g.play_cv.wait(lk, [] { return g.shutting_down.load() || !g.play_queue.empty(); });
            if (g.shutting_down.load()) break;
            cmd = std::move(g.play_queue.front());
            g.play_queue.pop_front();
        }

        if (cmd.steps.empty()) continue;

        g.playing.store(true);
        g.active_macro_id.store(cmd.macro_id);
        push_event(EVT_PLAY_STARTED, cmd.macro_id, cmd.mode);

        bool aborted = false;
        std::unordered_map<uint32_t, std::pair<uint32_t, bool>> held_keys;
        uint32_t held_mouse_mask = 0;

        do {
            for (const auto& st : cmd.steps) {
                if (g.stop_requested.load() || g.shutting_down.load()) {
                    aborted = true;
                    break;
                }
                // STEP_WAIT_STATE uses delay_ms as its own timeout, not a pre-delay.
                if (st.kind != STEP_WAIT_STATE && st.delay_ms > 0.0) {
                    sleep_precise_ms(st.delay_ms, g.stop_requested);
                    if (g.stop_requested.load() || g.shutting_down.load()) {
                        aborted = true;
                        break;
                    }
                }
                // Stop if target window lost focus during playback
                if (!matches_target_window(GetForegroundWindow())) {
                    aborted = true;
                    break;
                }
                bool ext = (st.flags & FLAG_EXTENDED) != 0;
                bool rel = (st.flags & FLAG_CLIENT_COORD) != 0;
                switch (st.kind) {
                    case STEP_KEY_DOWN:
                        deliver_key(st.vk, st.scan, ext, false);
                        held_keys[st.vk] = {st.scan, ext};
                        break;
                    case STEP_KEY_UP:
                        deliver_key(st.vk, st.scan, ext, true);
                        held_keys.erase(st.vk);
                        break;
                    case STEP_MOUSE_MOVE:
                        deliver_mouse_move(st.x, st.y, rel);
                        break;
                    case STEP_MOUSE_DOWN:
                        if (st.x != 0 || st.y != 0) deliver_mouse_move(st.x, st.y, rel);
                        deliver_mouse_btn(st.vk, false);
                        if (st.vk >= 1 && st.vk <= 5) held_mouse_mask |= (1u << st.vk);
                        break;
                    case STEP_MOUSE_UP:
                        if (st.x != 0 || st.y != 0) deliver_mouse_move(st.x, st.y, rel);
                        deliver_mouse_btn(st.vk, true);
                        if (st.vk >= 1 && st.vk <= 5) held_mouse_mask &= ~(1u << st.vk);
                        break;
                    case STEP_MOUSE_WHEEL:
                        deliver_mouse_wheel(st.wheel, false);
                        break;
                    case STEP_MOUSE_HWHEEL:
                        deliver_mouse_wheel(st.wheel, true);
                        break;
                    case STEP_WAIT_STATE: {
                        // vk = state_id, x = expected value, delay_ms = timeout (0 = single check)
                        int sid = static_cast<int>(st.vk);
                        int expected = static_cast<int>(st.x);
                        double timeout_ms = st.delay_ms;
                        // Without a connected adapter (or a Python state source) there is
                        // nothing to wait for: skip instead of stalling for the whole timeout.
                        if (!has_state_source()) {
                            break;
                        }
                        double deadline = timeout_ms > 0.0 ? (now_ms() + timeout_ms) : 0.0;
                        while (!g.stop_requested.load() && !g.shutting_down.load()) {
                            if (!matches_target_window(GetForegroundWindow())) {
                                aborted = true;
                                break;
                            }
                            if (query_client_state(sid) == expected) {
                                break;
                            }
                            if (deadline <= 0.0 || now_ms() >= deadline) {
                                break;  // single check (timeout 0) or timeout elapsed
                            }
                            Sleep(1);
                        }
                        break;
                    }
                    case STEP_DELAY:
                    default:
                        break;
                }
                if (aborted) {
                    break;
                }
            }
            if (aborted) break;
        } while ((cmd.mode == MODE_HOLD || cmd.mode == MODE_TOGGLE) &&
                 g.hold_active.load() && !g.stop_requested.load() && !g.shutting_down.load());

        release_held(held_keys, held_mouse_mask);
        g.playing.store(false);
        g.active_macro_id.store(0);
        push_event(aborted ? EVT_PLAY_STOPPED : EVT_PLAY_FINISHED, cmd.macro_id, 0);
    }
    timeEndPeriod(1);
}

void disp_thread_main() {
    while (!g.shutting_down.load()) {
        std::deque<MacroStep> local_rec;
        std::deque<EngineEvent> local_evt;
        {
            std::unique_lock<std::mutex> lk(g.disp_mutex);
            g.disp_cv.wait(lk, [] {
                return g.shutting_down.load() || !g.rec_queue.empty() || !g.evt_queue.empty();
            });
            local_rec.swap(g.rec_queue);
            local_evt.swap(g.evt_queue);
        }

        MacroRecordCallback rcb = nullptr;
        MacroEventCallback ecb = nullptr;
        void* ud = nullptr;
        {
            std::lock_guard<std::mutex> lk(g.cb_mutex);
            rcb = g.rec_cb;
            ecb = g.evt_cb;
            ud = g.user_data;
        }

        if (rcb) {
            for (const auto& s : local_rec) {
                rcb(&s, ud);
            }
        }
        if (ecb) {
            for (const auto& e : local_evt) {
                ecb(e.type, e.macro_id, e.detail, ud);
            }
        }
    }
}

} // namespace

extern "C" {

__declspec(dllexport) int __stdcall macro_init(
    MacroRecordCallback rec_cb, MacroEventCallback evt_cb, void* user_data) {
    if (g.initialized.load()) {
        std::lock_guard<std::mutex> lk(g.cb_mutex);
        g.rec_cb = rec_cb;
        g.evt_cb = evt_cb;
        g.user_data = user_data;
        return 1;
    }

    QueryPerformanceFrequency(&g.qpc_freq);
    g.shutting_down.store(false);
    g.stop_requested.store(false);
    g.hold_active.store(false);
    g.recording.store(false);
    g.playing.store(false);
    g.enabled.store(false);
    g.trigger_key_down = false;
    g.latched_trigger_vk = 0;

    {
        std::lock_guard<std::mutex> lk(g.cb_mutex);
        g.rec_cb = rec_cb;
        g.evt_cb = evt_cb;
        g.user_data = user_data;
    }

    g.hook_ready_evt = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    g.disp_thread = std::thread(disp_thread_main);
    g.play_thread = std::thread(play_thread_main);
    g.hook_thread = std::thread(hook_thread_main);

    if (g.hook_ready_evt) {
        WaitForSingleObject(g.hook_ready_evt, 3000);
        CloseHandle(g.hook_ready_evt);
        g.hook_ready_evt = nullptr;
    }

    g.initialized.store(true);
    return (g.kbd_hook != nullptr && g.mouse_hook != nullptr) ? 1 : 0;
}

__declspec(dllexport) void __stdcall macro_shutdown() {
    if (!g.initialized.exchange(false)) return;
    g.enabled.store(false);
    g.recording.store(false);
    g.hold_active.store(false);
    g.stop_requested.store(true);
    g.shutting_down.store(true);

    DWORD tid = g.hook_tid.load();
    if (tid != 0) {
        PostThreadMessageW(tid, WM_QUIT, 0, 0);
    }
    g.play_cv.notify_all();
    g.disp_cv.notify_all();

    if (g.hook_thread.joinable()) g.hook_thread.join();
    if (g.play_thread.joinable()) g.play_thread.join();
    if (g.disp_thread.joinable()) g.disp_thread.join();

    // Stop the input-adapter peer (unblock any pending connect/read, then join).
    if (g.peer.running.exchange(false)) {
        g.peer.connected.store(false);
        HANDLE kick = CreateFileW(g.peer.name.c_str(), GENERIC_READ | GENERIC_WRITE,
                                  0, nullptr, OPEN_EXISTING, 0, nullptr);
        if (kick != INVALID_HANDLE_VALUE) {
            CloseHandle(kick);
        }
        if (g.peer.thread.joinable()) {
            g.peer.thread.join();
        }
    }
    {
        std::lock_guard<std::mutex> lk(g.peer.mtx);
        g.peer.pipe = INVALID_HANDLE_VALUE;
        g.peer.pipe_write = INVALID_HANDLE_VALUE;
        if (g.peer.write_ov.hEvent) {
            CloseHandle(g.peer.write_ov.hEvent);
            g.peer.write_ov = OVERLAPPED{};
        }
        g.peer.resp_ready = false;
    }
    {
        std::lock_guard<std::mutex> lk(g.sink_mutex);
        g.user_sink = InputSinkApi{};
        g.state_query = nullptr;
    }

    {
        std::lock_guard<std::mutex> lk(g.bind_mutex);
        g.bindings.clear();
    }
}

__declspec(dllexport) int __stdcall macro_set_enabled(int enabled) {
    g.enabled.store(enabled != 0);
    if (!enabled) {
        request_stop_all(0);
        g.trigger_key_down = false;
        g.latched_trigger_vk = 0;
    }
    return 1;
}

__declspec(dllexport) int __stdcall macro_set_target_window(
    const wchar_t* process_substr, const wchar_t* title_substr) {
    std::lock_guard<std::mutex> lk(g.filter_mutex);
    g.target_proc = process_substr ? to_lower(process_substr) : L"";
    g.target_title = title_substr ? to_lower(title_substr) : L"";
    return 1;
}

__declspec(dllexport) int __stdcall macro_set_stop_hotkey(uint32_t vk, uint32_t mods) {
    g.stop_vk.store(vk);
    g.stop_mods.store(mods);
    return 1;
}

__declspec(dllexport) int __stdcall macro_clear_bindings() {
    std::lock_guard<std::mutex> lk(g.bind_mutex);
    g.bindings.clear();
    return 1;
}

__declspec(dllexport) int __stdcall macro_set_binding(const MacroBindingC* binding) {
    if (!binding) return 0;
    MacroDef def;
    def.id = binding->id;
    def.mode = binding->mode;
    def.trigger_vk = binding->trigger_vk;
    def.trigger_mods = binding->trigger_mods;
    if (binding->steps && binding->step_count > 0) {
        def.steps.assign(binding->steps, binding->steps + binding->step_count);
    }
    std::lock_guard<std::mutex> lk(g.bind_mutex);
    g.bindings[def.id] = std::move(def);
    return 1;
}

__declspec(dllexport) int __stdcall macro_start_record(
    int record_mouse_move, int min_move_interval_ms, int use_client_coords) {
    if (!g.initialized.load()) return 0;
    request_stop_all(0);
    g.rec_mouse_move.store(record_mouse_move != 0);
    g.rec_min_move_ms.store(std::max(1, min_move_interval_ms));
    g.rec_client_coords.store(use_client_coords != 0);
    g.last_rec_tick.store(0);
    g.last_move_tick.store(0);
    g.recording.store(true);
    push_event(EVT_RECORD_STARTED, 0, 0);
    return 1;
}

__declspec(dllexport) int __stdcall macro_stop_record() {
    if (g.recording.exchange(false)) {
        push_event(EVT_RECORD_STOPPED, 0, 0);
    }
    return 1;
}

__declspec(dllexport) int __stdcall macro_trigger_play(uint32_t macro_id) {
    if (!g.initialized.load()) return 0;
    MacroDef def;
    {
        std::lock_guard<std::mutex> lk(g.bind_mutex);
        auto it = g.bindings.find(macro_id);
        if (it == g.bindings.end()) return 0;
        def = it->second;
    }
    // Force once-mode for manual UI test trigger if hold is not physically held
    def.mode = MODE_ONCE;
    g.stop_requested.store(false);
    g.hold_active.store(false);
    enqueue_play(def);
    return 1;
}

__declspec(dllexport) int __stdcall macro_emergency_stop() {
    request_stop_all(3);
    return 1;
}

__declspec(dllexport) int __stdcall macro_get_status(
    int* out_enabled, int* out_recording, int* out_playing, uint32_t* out_active_macro_id) {
    if (out_enabled) *out_enabled = g.enabled.load() ? 1 : 0;
    if (out_recording) *out_recording = g.recording.load() ? 1 : 0;
    if (out_playing) *out_playing = g.playing.load() ? 1 : 0;
    if (out_active_macro_id) *out_active_macro_id = g.active_macro_id.load();
    return 1;
}

__declspec(dllexport) int __stdcall macro_is_target_active() {
    return matches_target_window(GetForegroundWindow()) ? 1 : 0;
}

// ---- Client input-adapter integration (optional; SendInput fallback stays active when unset) ----

__declspec(dllexport) int __stdcall macro_set_peer(const wchar_t* pipe_name) {
    if (!g.initialized.load()) return 0;
    std::lock_guard<std::mutex> lk(g.peer.mtx);
    if (g.peer.running.exchange(true)) {
        return 1;
    }
    if (pipe_name && *pipe_name) {
        g.peer.name = (pipe_name[0] == L'\\')
                          ? std::wstring(pipe_name)
                          : (L"\\\\.\\pipe\\" + std::wstring(pipe_name));
    }
    try {
        g.peer.thread = std::thread(pipe_server_main);
    } catch (...) {
        g.peer.running.store(false);
        return 0;
    }
    return 1;
}

__declspec(dllexport) int __stdcall macro_bridge_connected() {
    return g.peer.connected.load() ? 1 : 0;
}

__declspec(dllexport) int __stdcall macro_set_state_query(int (*fn)(int)) {
    std::lock_guard<std::mutex> lk(g.sink_mutex);
    g.state_query = fn;
    return 1;
}

__declspec(dllexport) int __stdcall macro_set_input_sink(const InputSinkApi* sink) {
    std::lock_guard<std::mutex> lk(g.sink_mutex);
    if (!sink) {
        g.user_sink = InputSinkApi{};
    } else {
        memcpy(&g.user_sink, sink, sizeof(InputSinkApi));
    }
    return 1;
}

__declspec(dllexport) int __stdcall macro_get_peer_stats(int* out_connected, uint64_t* out_in, uint64_t* out_out) {
    if (out_connected) *out_connected = g.peer.connected.load() ? 1 : 0;
    if (out_in) *out_in = g.peer.stat_in.load();
    if (out_out) *out_out = g.peer.stat_out.load();
    return 1;
}

} // extern "C"
