using SsjjOverlay.Aimbot;
using SsjjOverlay.Config;
using SsjjOverlay.Models;

namespace SsjjOverlay.Runtime;

public enum RuntimePhase
{
    Unconfigured,
    WaitingForTarget,
    Active,
    Degraded,
    Stopped
}

public sealed class RuntimeController : IDisposable
{
    private readonly GameConfig _config;
    private readonly bool _offsetsReady;
    private readonly IGameDataProvider _dataProvider;
    private readonly SnapshotBuffer _snapshotBuffer;
    private readonly AimbotController _aimbot;
    private readonly IAimInputSink _aimInputSink;
    private readonly AppLogger _logger;
    private readonly CancellationTokenSource _cts = new();

    private Task? _workerTask;
    private bool _prevEspKey;
    private bool _prevAimKey;

    public RuntimePhase Phase { get; private set; }
    public bool EspEnabled { get; private set; }
    public bool AimEnabled { get; private set; }
    public IntPtr TargetHwnd { get; private set; } = IntPtr.Zero;

    public event Action? ExitRequested;

    public RuntimeController(
        ConfigValidationResult validation,
        IGameDataProvider dataProvider,
        SnapshotBuffer snapshotBuffer,
        AimbotController aimbot,
        IAimInputSink aimInputSink,
        AppLogger logger)
    {
        _config = validation.Config;
        _offsetsReady = validation.IsOffsetsReady;
        _dataProvider = dataProvider;
        _snapshotBuffer = snapshotBuffer;
        _aimbot = aimbot;
        _aimInputSink = aimInputSink;
        _logger = logger;

        EspEnabled = _offsetsReady && _config.Esp.EnabledByDefault;
        AimEnabled = _offsetsReady && _config.Aimbot.EnabledByDefault;
        Phase = _offsetsReady ? RuntimePhase.WaitingForTarget : RuntimePhase.Unconfigured;
    }

    public void Start()
    {
        _logger.Info($"RuntimeController starting in phase: {Phase} (provider={_dataProvider.ProviderName})");
        _workerTask = Task.Run(() => WorkerLoopAsync(_cts.Token));
    }

    private async Task WorkerLoopAsync(CancellationToken ct)
    {
        int intervalMs = Math.Max(4, 1000 / Math.Clamp(_config.Esp.TargetFps, 10, 240));

        while (!ct.IsCancellationRequested)
        {
            try
            {
                PollHotkeys();

                if (!_offsetsReady)
                {
                    Phase = RuntimePhase.Unconfigured;
                    _snapshotBuffer.Publish(GameSnapshot.Empty("Config offsets not populated (safe-disabled)."));
                }
                else
                {
                    if (!_dataProvider.IsAttached)
                    {
                        if (_dataProvider.TryAttach(_config, out string attachReason))
                        {
                            Phase = RuntimePhase.Active;
                            _logger.Info($"Data provider attached: {attachReason}");
                        }
                        else
                        {
                            Phase = RuntimePhase.WaitingForTarget;
                            _snapshotBuffer.Publish(GameSnapshot.Empty(attachReason));
                        }
                    }

                    if (_dataProvider.IsAttached)
                    {
                        var snapshot = _dataProvider.ReadSnapshot();
                        _snapshotBuffer.Publish(snapshot);

                        if (!snapshot.IsValid)
                        {
                            Phase = RuntimePhase.Degraded;
                            _aimbot.Reset();
                        }
                        else
                        {
                            Phase = RuntimePhase.Active;
                            bool aimHold = Win32Native.IsKeyDown(_config.Hotkeys.AimHoldVk);
                            if (AimEnabled && aimHold)
                            {
                                var step = _aimbot.ComputeStep(snapshot, _config.Aimbot, 1920, 1080, isActive: true);
                                if (step.HasTarget)
                                {
                                    _aimInputSink.ApplyRelativeDelta(step.DeltaX, step.DeltaY);
                                }
                            }
                            else
                            {
                                _aimbot.Reset();
                            }
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                Phase = RuntimePhase.Degraded;
                _aimbot.Reset();
                _logger.Error($"WorkerLoop exception: {ex.Message}");
            }

            try
            {
                await Task.Delay(intervalMs, ct);
            }
            catch (OperationCanceledException)
            {
                break;
            }
        }

        SafeShutdownCleanup();
    }

    private void PollHotkeys()
    {
        if (Win32Native.IsKeyDown(_config.Hotkeys.SafeExitVk))
        {
            _logger.Info("Safe exit hotkey pressed.");
            ExitRequested?.Invoke();
            return;
        }

        bool espKey = Win32Native.IsKeyDown(_config.Hotkeys.ToggleEspVk);
        if (espKey && !_prevEspKey)
        {
            EspEnabled = !EspEnabled;
            _logger.Info($"ESP toggled -> {(EspEnabled ? "ON" : "OFF")}");
        }
        _prevEspKey = espKey;

        bool aimKey = Win32Native.IsKeyDown(_config.Hotkeys.ToggleAimbotVk);
        if (aimKey && !_prevAimKey)
        {
            AimEnabled = !AimEnabled;
            if (!AimEnabled) _aimbot.Reset();
            _logger.Info($"Aimbot toggled -> {(AimEnabled ? "ON" : "OFF")}");
        }
        _prevAimKey = aimKey;
    }

    private void SafeShutdownCleanup()
    {
        Phase = RuntimePhase.Stopped;
        EspEnabled = false;
        AimEnabled = false;
        _aimbot.Reset();
        _aimInputSink.ResetState();
        _dataProvider.Detach();
        _logger.Info("Safe shutdown cleanup completed.");
    }

    public void Dispose()
    {
        _cts.Cancel();
        try
        {
            _workerTask?.Wait(TimeSpan.FromSeconds(2));
        }
        catch
        {
            // Ignore cancellation/wait exceptions during teardown
        }
        _cts.Dispose();
        _dataProvider.Dispose();
    }
}
