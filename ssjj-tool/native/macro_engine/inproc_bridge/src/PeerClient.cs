using System;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Threading;
using Microsoft.Win32.SafeHandles;
using UnityEngine;

namespace SSJJMacro;

/// <summary>
/// Named-pipe client that connects to the macro toolbar (which hosts the pipe server). It
/// receives play-step input events (keys / mouse / wheel) and answers runtime-state queries.
/// Auto-reconnects while the toolbar is running.
///
/// Wire protocol (little-endian, mirrors native/macro_engine/macro_engine.cpp):
///   0  deliver key    [down u8][vk u8]
///   1  mouse move     [x i32][y i32][client_relative u8]
///   2  mouse button   [down u8][btn u8]
///   3  mouse wheel    [delta i32][horizontal u8]
///   4  state query    [state_id u8]            (toolbar -> bridge)
///   5  state response [state_id u8][value i32] (bridge -> toolbar)
/// </summary>
public sealed class PeerClient
{
    public const string PipeName = "ssjj-macro-peer";

    private const byte MsgDeliverKey = 0;
    private const byte MsgMouseMove = 1;
    private const byte MsgMouseBtn = 2;
    private const byte MsgMouseWheel = 3;
    private const byte MsgStateQuery = 4;
    private const byte MsgStateResp = 5;

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool PeekNamedPipe(
        SafePipeHandle hNamedPipe,
        IntPtr lpBuffer,
        uint nBufferSize,
        IntPtr lpBytesRead,
        out uint lpTotalBytesAvail,
        IntPtr lpBytesLeftThisMessage);

    private volatile bool _running;
    private Thread _thread;

    public PeerClient()
    {
    }

    public bool IsRunning => _running;

    public void Start()
    {
        if (_running)
        {
            return;
        }
        _running = true;
        _thread = new Thread(Loop) { IsBackground = true, Name = "SSJJ.Macro.PeerClient" };
        _thread.Start();
    }

    public void Stop()
    {
        _running = false;
        try
        {
            _thread?.Join(500);
        }
        catch
        {
            // ignore
        }
        _thread = null;
    }

    private void Loop()
    {
        while (_running)
        {
            try
            {
                ServeConnection();
            }
            catch (Exception ex)
            {
                Debug.LogWarning("[SSJJ.Macro] peer error: " + ex.Message);
            }
            if (_running)
            {
                Thread.Sleep(150);
            }
        }
    }

    private void ServeConnection()
    {
        using (NamedPipeClientStream pipe = new NamedPipeClientStream(".", PipeName, PipeDirection.InOut))
        {
            try
            {
                pipe.Connect(1000);
            }
            catch (Exception)
            {
                return; // toolbar server not up yet; retry after Loop's sleep
            }

            byte[] header = new byte[1];
            try
            {
                while (_running)
                {
                    // PeekNamedPipe is non-blocking: it reports how many bytes are buffered
                    // (unlike PipeStream.Peek, which does a blocking ReadFile and would make
                    // Stop() unresponsive). It also fails once the server has gone away.
                    uint available;
                    if (!PeekNamedPipe(pipe.SafePipeHandle, IntPtr.Zero, 0, IntPtr.Zero, out available, IntPtr.Zero))
                    {
                        break; // disconnected
                    }
                    if (available == 0)
                    {
                        Thread.Sleep(2);
                        continue;
                    }
                    int n = pipe.Read(header, 0, 1);
                    if (n != 1)
                    {
                        break;
                    }
                    if (!HandleMessage(pipe, header[0]))
                    {
                        break;
                    }
                }
            }
            finally
            {
                // Dropping the connection while the macro still "holds" keys would leave the
                // adapter stuck in the pressed state (GetKey true forever). Release everything.
                InputAdapter.Instance?.Reset();
            }
        }
    }

    private bool HandleMessage(NamedPipeClientStream pipe, byte type)
    {
        switch (type)
        {
            case MsgDeliverKey:
            {
                byte down = ReadByte(pipe);
                byte vk = ReadByte(pipe);
                InputAdapter.Instance?.SetKey(ToUnityKey(vk), down != 0);
                return true;
            }
            case MsgMouseMove:
            {
                int x = ReadInt32(pipe);
                int y = ReadInt32(pipe);
                ReadByte(pipe); // client_relative flag unused in the adapter (absolute deltas)
                InputAdapter.Instance?.SetMouseMove(x, y);
                return true;
            }
            case MsgMouseBtn:
            {
                byte down = ReadByte(pipe);
                byte btn = ReadByte(pipe);
                int button = (btn >= 1 && btn <= 5) ? btn - 1 : btn; // 1..5 -> Unity 0..4
                InputAdapter.Instance?.SetMouseButton(button, down != 0);
                return true;
            }
            case MsgMouseWheel:
            {
                int delta = ReadInt32(pipe);
                ReadByte(pipe); // horizontal flag unused (wheel axis vertical)
                InputAdapter.Instance?.SetMouseWheel(delta);
                return true;
            }
            case MsgStateQuery:
            {
                byte stateId = ReadByte(pipe);
                WriteResponse(pipe, stateId);
                return true;
            }
            default:
                return false; // protocol mismatch -> reconnect
        }
    }

    private static void WriteResponse(NamedPipeClientStream pipe, byte stateId)
    {
        int value;
        switch (stateId)
        {
            case ClientState.StateGround:
                value = ClientState.Ground;
                break;
            case ClientState.StateWeaponSlot:
                value = ClientState.WeaponSlot;
                break;
            default:
                value = -1;
                break;
        }
        byte[] msg = new byte[6];
        msg[0] = MsgStateResp;
        msg[1] = stateId;
        BitConverter.GetBytes(value).CopyTo(msg, 2);
        pipe.Write(msg, 0, msg.Length);
        pipe.Flush();
    }

    /// <summary>
    /// Windows virtual-key code -> UnityEngine.KeyCode. Only a few values coincide between the
    /// two enums (letters/digits/space/Enter/Tab/Esc/Backspace); everything else (F-keys,
    /// modifiers, arrows, navigation keys, numpad, OEM punctuation) needs an explicit mapping.
    /// </summary>
    private static KeyCode ToUnityKey(int vk)
    {
        // Letters: VK 'A'..'Z' (0x41..0x5A) -> KeyCode.a..z (0x61..0x7A).
        if (vk >= 0x41 && vk <= 0x5A)
        {
            return (KeyCode)(vk + 0x20);
        }
        // Top-row digits: VK '0'..'9' -> KeyCode.Alpha0..Alpha9 (same numeric value).
        if (vk >= 0x30 && vk <= 0x39)
        {
            return (KeyCode)vk;
        }
        // Function keys: VK_F1 (0x70) .. VK_F12 (0x7B) -> KeyCode.F1 (282) .. F12 (293).
        if (vk >= 0x70 && vk <= 0x7B)
        {
            return (KeyCode)((int)KeyCode.F1 + (vk - 0x70));
        }
        // Numpad digits: VK_NUMPAD0 (0x60) .. VK_NUMPAD9 (0x69) -> KeyCode.Keypad0 (256) ...
        if (vk >= 0x60 && vk <= 0x69)
        {
            return (KeyCode)((int)KeyCode.Keypad0 + (vk - 0x60));
        }
        switch (vk)
        {
            case 0x08: return KeyCode.Backspace;
            case 0x09: return KeyCode.Tab;
            case 0x0D: return KeyCode.Return;
            case 0x13: return KeyCode.Pause;
            case 0x14: return KeyCode.CapsLock;
            case 0x1B: return KeyCode.Escape;
            case 0x20: return KeyCode.Space;
            case 0x21: return KeyCode.PageUp;
            case 0x22: return KeyCode.PageDown;
            case 0x23: return KeyCode.End;
            case 0x24: return KeyCode.Home;
            case 0x25: return KeyCode.LeftArrow;
            case 0x26: return KeyCode.UpArrow;
            case 0x27: return KeyCode.RightArrow;
            case 0x28: return KeyCode.DownArrow;
            case 0x2C: return KeyCode.Print;
            case 0x2D: return KeyCode.Insert;
            case 0x2E: return KeyCode.Delete;
            case 0x6A: return KeyCode.KeypadMultiply;
            case 0x6B: return KeyCode.KeypadPlus;
            case 0x6D: return KeyCode.KeypadMinus;
            case 0x6E: return KeyCode.KeypadPeriod;
            case 0x6F: return KeyCode.KeypadDivide;
            case 0x90: return KeyCode.Numlock;
            case 0x91: return KeyCode.ScrollLock;
            // Modifiers: generic VK maps to the left variant; explicit L/R keep their side.
            case 0x10: return KeyCode.LeftShift;
            case 0xA0: return KeyCode.LeftShift;
            case 0xA1: return KeyCode.RightShift;
            case 0x11: return KeyCode.LeftControl;
            case 0xA2: return KeyCode.LeftControl;
            case 0xA3: return KeyCode.RightControl;
            case 0x12: return KeyCode.LeftAlt;
            case 0xA4: return KeyCode.LeftAlt;
            case 0xA5: return KeyCode.RightAlt;
            case 0x5B: return KeyCode.LeftWindows;
            case 0x5C: return KeyCode.RightWindows;
            // OEM punctuation (US layout).
            case 0xBA: return KeyCode.Semicolon;
            case 0xBB: return KeyCode.Equals;
            case 0xBC: return KeyCode.Comma;
            case 0xBD: return KeyCode.Minus;
            case 0xBE: return KeyCode.Period;
            case 0xBF: return KeyCode.Slash;
            case 0xC0: return KeyCode.BackQuote;
            case 0xDB: return KeyCode.LeftBracket;
            case 0xDC: return KeyCode.Backslash;
            case 0xDD: return KeyCode.RightBracket;
            case 0xDE: return KeyCode.Quote;
            default: return (KeyCode)vk;
        }
    }

    private static byte ReadByte(NamedPipeClientStream pipe)
    {
        int b = pipe.ReadByte();
        if (b < 0)
        {
            throw new EndOfStreamException();
        }
        return (byte)b;
    }

    private static int ReadInt32(NamedPipeClientStream pipe)
    {
        byte[] b = new byte[4];
        int offset = 0;
        while (offset < 4)
        {
            int n = pipe.Read(b, offset, 4 - offset);
            if (n <= 0)
            {
                throw new EndOfStreamException();
            }
            offset += n;
        }
        return BitConverter.ToInt32(b, 0);
    }
}
