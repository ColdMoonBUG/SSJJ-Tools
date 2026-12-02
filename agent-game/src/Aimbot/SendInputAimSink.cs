using System.Runtime.InteropServices;

namespace SsjjOverlay.Aimbot;

/// <summary>
/// Standard Win32 SendInput (INPUT_MOUSE relative delta) sink with per-tick clamping and safe reset.
/// </summary>
public sealed class SendInputAimSink : IAimInputSink
{
    private const uint INPUT_MOUSE = 0;
    private const uint MOUSEEVENTF_MOVE = 0x0001;

    private readonly float _maxStepPixels;
    private float _residualX;
    private float _residualY;

    public SendInputAimSink(float maxStepPixels = 25.0f)
    {
        _maxStepPixels = Math.Clamp(maxStepPixels, 1.0f, 100.0f);
    }

    public void ApplyRelativeDelta(float dx, float dy)
    {
        if (float.IsNaN(dx) || float.IsNaN(dy) || float.IsInfinity(dx) || float.IsInfinity(dy))
            return;

        float clampedX = Math.Clamp(dx, -_maxStepPixels, _maxStepPixels) + _residualX;
        float clampedY = Math.Clamp(dy, -_maxStepPixels, _maxStepPixels) + _residualY;

        int moveX = (int)MathF.Truncate(clampedX);
        int moveY = (int)MathF.Truncate(clampedY);

        _residualX = clampedX - moveX;
        _residualY = clampedY - moveY;

        if (moveX == 0 && moveY == 0)
            return;

        var input = new INPUT
        {
            type = INPUT_MOUSE,
            U = new InputUnion
            {
                mi = new MOUSEINPUT
                {
                    dx = moveX,
                    dy = moveY,
                    mouseData = 0,
                    dwFlags = MOUSEEVENTF_MOVE,
                    time = 0,
                    dwExtraInfo = IntPtr.Zero
                }
            }
        };

        _ = SendInput(1, new[] { input }, Marshal.SizeOf<INPUT>());
    }

    public void ResetState()
    {
        _residualX = 0f;
        _residualY = 0f;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct INPUT
    {
        public uint type;
        public InputUnion U;
    }

    [StructLayout(LayoutKind.Explicit)]
    private struct InputUnion
    {
        [FieldOffset(0)] public MOUSEINPUT mi;
        [FieldOffset(0)] public KEYBDINPUT ki;
        [FieldOffset(0)] public HARDWAREINPUT hi;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct MOUSEINPUT
    {
        public int dx;
        public int dy;
        public uint mouseData;
        public uint dwFlags;
        public uint time;
        public IntPtr dwExtraInfo;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct KEYBDINPUT
    {
        public ushort wVk;
        public ushort wScan;
        public uint dwFlags;
        public uint time;
        public IntPtr dwExtraInfo;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct HARDWAREINPUT
    {
        public uint uMsg;
        public ushort wParamL;
        public ushort wParamH;
    }

    [DllImport("user32.dll", SetLastError = true)]
    private static extern uint SendInput(uint nInputs, INPUT[] pInputs, int cbSize);
}
