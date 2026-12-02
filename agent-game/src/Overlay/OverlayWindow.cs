using System.Drawing;
using System.Windows.Forms;
using SsjjOverlay.Config;
using SsjjOverlay.Models;
using SsjjOverlay.Runtime;

namespace SsjjOverlay.Overlay;

public sealed class OverlayWindow : Form
{
    private readonly SnapshotBuffer _snapshotBuffer;
    private readonly EspRenderer _renderer = new();
    private readonly System.Windows.Forms.Timer _renderTimer;
    private readonly Func<(EspConfig Config, string Status, bool EspOn, bool AimOn, IntPtr TargetHwnd)> _stateProvider;

    public OverlayWindow(
        SnapshotBuffer snapshotBuffer,
        int targetFps,
        Func<(EspConfig Config, string Status, bool EspOn, bool AimOn, IntPtr TargetHwnd)> stateProvider)
    {
        _snapshotBuffer = snapshotBuffer;
        _stateProvider = stateProvider;

        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        TopMost = true;
        DoubleBuffered = true;
        BackColor = Color.Magenta;
        TransparencyKey = Color.Magenta;
        StartPosition = FormStartPosition.Manual;
        Bounds = new Rectangle(0, 0, 800, 600);

        _renderTimer = new System.Windows.Forms.Timer
        {
            Interval = Math.Max(4, 1000 / Math.Clamp(targetFps, 10, 240))
        };
        _renderTimer.Tick += (_, _) => OnRenderTick();
        _renderTimer.Start();
    }

    protected override CreateParams CreateParams
    {
        get
        {
            var cp = base.CreateParams;
            cp.ExStyle |= Win32Native.WS_EX_LAYERED
                        | Win32Native.WS_EX_TRANSPARENT
                        | Win32Native.WS_EX_TOPMOST
                        | Win32Native.WS_EX_TOOLWINDOW
                        | Win32Native.WS_EX_NOACTIVATE;
            return cp;
        }
    }

    protected override bool ShowWithoutActivation => true;

    private void OnRenderTick()
    {
        var state = _stateProvider();
        SyncWithTargetWindow(state.TargetHwnd);
        Invalidate();
    }

    private void SyncWithTargetWindow(IntPtr targetHwnd)
    {
        if (targetHwnd == IntPtr.Zero || !Win32Native.IsWindow(targetHwnd))
            return;

        if (Win32Native.GetClientRect(targetHwnd, out var clientRect))
        {
            var topLeft = new Win32Native.POINT { X = clientRect.Left, Y = clientRect.Top };
            if (Win32Native.ClientToScreen(targetHwnd, ref topLeft))
            {
                int w = Math.Max(1, clientRect.Right - clientRect.Left);
                int h = Math.Max(1, clientRect.Bottom - clientRect.Top);
                if (Left != topLeft.X || Top != topLeft.Y || Width != w || Height != h)
                {
                    SetBounds(topLeft.X, topLeft.Y, w, h);
                }
            }
        }
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        base.OnPaint(e);
        var state = _stateProvider();
        var snapshot = _snapshotBuffer.Latest;
        _renderer.Render(
            e.Graphics,
            ClientSize.Width,
            ClientSize.Height,
            snapshot,
            state.Config,
            state.Status,
            state.EspOn,
            state.AimOn);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            _renderTimer.Stop();
            _renderTimer.Dispose();
            _renderer.Dispose();
        }
        base.Dispose(disposing);
    }
}
