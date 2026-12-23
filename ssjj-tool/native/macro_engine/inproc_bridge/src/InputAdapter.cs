using System.Collections.Generic;
using System.Reflection;
using Assets.Scripts.Input;
using UnityEngine;

namespace SSJJMacro;

/// <summary>
/// Pass-through <see cref="IDeviceInput"/> adapter. The macro toolbar delivers key / mouse /
/// wheel events over the named pipe; this adapter folds those events into the game's normal
/// per-frame input reads, exactly as a real input device would. No game memory is read or
/// written: the only interface used is the game's own input pipeline.
/// </summary>
public sealed class InputAdapter : IDeviceInput
{
    // Upper bound for buffered mouse movement so that a game configured for raw input (which
    // never polls GetAxis("Mouse X"/"Mouse Y")) cannot grow the accumulator without limit.
    private const float MaxBufferedMouseDelta = 4096f;

    private readonly object _lock = new object();
    private readonly Dictionary<KeyCode, bool> _keyHeld = new Dictionary<KeyCode, bool>();
    private readonly Dictionary<KeyCode, int> _keyEdges = new Dictionary<KeyCode, int>();
    private readonly Dictionary<int, bool> _mouseHeld = new Dictionary<int, bool>();
    private readonly Dictionary<int, int> _mouseEdges = new Dictionary<int, int>();
    private readonly Dictionary<int, int> _mouseUpEdges = new Dictionary<int, int>();
    private Vector2 _mouseDelta;    // additive offset consumed by "Mouse X"/"Mouse Y"
    private float _wheelDelta;      // additive offset consumed by "Mouse ScrollWheel"
    private Vector2 _lastAbs;       // last delivered absolute mouse coordinate
    private bool _hasLastAbs;

    private static IDeviceInput _previousDevice;

    public static InputAdapter Instance { get; private set; }

    public static void Install()
    {
        if (Instance != null)
        {
            return;
        }
        InputCollector collector = InputCollector.Instance;
        if (collector == null)
        {
            Debug.LogWarning("[SSJJ.Macro] InputCollector.Instance is null; input adapter not installed.");
            return;
        }
        _previousDevice = CaptureCurrentDevice(collector);
        Instance = new InputAdapter();
        collector.SetDeviceInput((IDeviceInput)(object)Instance);
    }

    public static void Uninstall()
    {
        if (Instance == null)
        {
            return;
        }
        Instance.Reset();
        InputCollector collector = InputCollector.Instance;
        if (collector != null)
        {
            // Restore the device that was installed before us (the game's own UnityInput, or
            // whatever another component had plugged in). Fall back to UnityInput, which is
            // what InputCollector.Start() installs by default.
            IDeviceInput restore = _previousDevice ?? (IDeviceInput)(object)new UnityInput();
            collector.SetDeviceInput(restore);
        }
        _previousDevice = null;
        Instance = null;
    }

    private static IDeviceInput CaptureCurrentDevice(InputCollector collector)
    {
        try
        {
            FieldInfo fi = typeof(InputCollector).GetField(
                "_input", BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public);
            if (fi != null)
            {
                return fi.GetValue(collector) as IDeviceInput;
            }
        }
        catch
        {
            // fall through: Uninstall will restore a default UnityInput
        }
        return null;
    }

    public void Reset()
    {
        lock (_lock)
        {
            _keyHeld.Clear();
            _keyEdges.Clear();
            _mouseHeld.Clear();
            _mouseEdges.Clear();
            _mouseUpEdges.Clear();
            _mouseDelta = Vector2.zero;
            _wheelDelta = 0f;
            _hasLastAbs = false;
            _lastAbs = Vector2.zero;
        }
    }

    // ---------------- called from the named-pipe reader thread ----------------

    public void SetKey(KeyCode key, bool down)
    {
        lock (_lock)
        {
            bool wasHeld = _keyHeld.TryGetValue(key, out bool held) && held;
            _keyHeld[key] = down;
            if (down)
            {
                if (!wasHeld)
                {
                    _keyEdges[key] = (_keyEdges.TryGetValue(key, out int edges) ? edges : 0) + 1;
                }
            }
            // A release must NOT clear a pending down edge: a tap whose down+up both arrive
            // between two frames would otherwise be dropped completely (GetKeyDown never true).
            // Pending edges are consumed only by GetKeyDown.
        }
    }

    public void SetMouseButton(int button, bool down)
    {
        lock (_lock)
        {
            bool wasHeld = _mouseHeld.TryGetValue(button, out bool held) && held;
            _mouseHeld[button] = down;
            if (down)
            {
                if (!wasHeld)
                {
                    _mouseEdges[button] = (_mouseEdges.TryGetValue(button, out int edges) ? edges : 0) + 1;
                }
            }
            else if (wasHeld)
            {
                // Report a release edge once (consumed by GetMouseButtonUp). The pending down
                // edge is intentionally kept for GetMouseButtonDown.
                _mouseUpEdges[button] = (_mouseUpEdges.TryGetValue(button, out int up) ? up : 0) + 1;
            }
        }
    }

    public void SetMouseMove(int x, int y)
    {
        lock (_lock)
        {
            Vector2 cur = new Vector2(x, y);
            if (_hasLastAbs)
            {
                _mouseDelta += cur - _lastAbs;
                if (_mouseDelta.x > MaxBufferedMouseDelta) _mouseDelta.x = MaxBufferedMouseDelta;
                else if (_mouseDelta.x < -MaxBufferedMouseDelta) _mouseDelta.x = -MaxBufferedMouseDelta;
                if (_mouseDelta.y > MaxBufferedMouseDelta) _mouseDelta.y = MaxBufferedMouseDelta;
                else if (_mouseDelta.y < -MaxBufferedMouseDelta) _mouseDelta.y = -MaxBufferedMouseDelta;
            }
            _lastAbs = cur;
            _hasLastAbs = true;
        }
    }

    public void SetMouseWheel(int delta)
    {
        lock (_lock)
        {
            _wheelDelta += delta;
        }
    }

    // ---------------- IDeviceInput ----------------

    public bool AnyKey()
    {
        lock (_lock)
        {
            foreach (KeyValuePair<KeyCode, bool> kv in _keyHeld)
            {
                if (kv.Value)
                {
                    return true;
                }
            }
            foreach (KeyValuePair<int, bool> kv in _mouseHeld)
            {
                if (kv.Value)
                {
                    return true;
                }
            }
        }
        return Input.anyKey;
    }

    public bool AnyKeyDown()
    {
        lock (_lock)
        {
            foreach (KeyValuePair<KeyCode, int> kv in _keyEdges)
            {
                if (kv.Value > 0)
                {
                    return true;
                }
            }
            // InputCollector only polls GetMouseButtonDown() inside the `AnyKeyDown || AnyKey`
            // branch, so pending mouse edges must be reported here as well.
            foreach (KeyValuePair<int, int> kv in _mouseEdges)
            {
                if (kv.Value > 0)
                {
                    return true;
                }
            }
        }
        return Input.anyKeyDown;
    }

    public float GetAxis(string axis)
    {
        if (axis == "Mouse X")
        {
            float v;
            lock (_lock)
            {
                v = _mouseDelta.x;
                _mouseDelta.x = 0f;
            }
            return Input.GetAxis(axis) + v;
        }
        if (axis == "Mouse Y")
        {
            float v;
            lock (_lock)
            {
                v = _mouseDelta.y;
                _mouseDelta.y = 0f;
            }
            return Input.GetAxis(axis) + v;
        }
        if (axis == "Mouse ScrollWheel")
        {
            float v;
            lock (_lock)
            {
                v = _wheelDelta;
                _wheelDelta = 0f;
            }
            return Input.GetAxis(axis) + v;
        }
        return Input.GetAxis(axis);
    }

    public bool GetKey(KeyCode key)
    {
        lock (_lock)
        {
            if (_keyHeld.TryGetValue(key, out bool held) && held)
            {
                return true;
            }
        }
        return Input.GetKey(key);
    }

    public bool GetKeyDown(KeyCode key)
    {
        lock (_lock)
        {
            if (_keyEdges.TryGetValue(key, out int edges) && edges > 0)
            {
                _keyEdges[key] = edges - 1;
                return true;
            }
        }
        return Input.GetKeyDown(key);
    }

    public bool GetMouseButton(int button)
    {
        lock (_lock)
        {
            if (_mouseHeld.TryGetValue(button, out bool held) && held)
            {
                return true;
            }
        }
        return Input.GetMouseButton(button);
    }

    public bool GetMouseButtonDown(int button)
    {
        lock (_lock)
        {
            if (_mouseEdges.TryGetValue(button, out int edges) && edges > 0)
            {
                _mouseEdges[button] = edges - 1;
                return true;
            }
        }
        return Input.GetMouseButtonDown(button);
    }

    public bool GetMouseButtonUp(int button)
    {
        lock (_lock)
        {
            if (_mouseUpEdges.TryGetValue(button, out int up) && up > 0)
            {
                _mouseUpEdges[button] = up - 1;
                return true;
            }
        }
        return Input.GetMouseButtonUp(button);
    }
}
