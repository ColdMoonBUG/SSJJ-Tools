using System.Numerics;
using System.Windows.Forms;
using SsjjOverlay.Aimbot;
using SsjjOverlay.Config;
using SsjjOverlay.Memory;
using SsjjOverlay.Models;
using SsjjOverlay.Overlay;
using SsjjOverlay.Runtime;

namespace SsjjOverlay;

internal static class Program
{
    [STAThread]
    private static int Main(string[] args)
    {
        bool checkOnly = args.Any(a => string.Equals(a, "--check", StringComparison.OrdinalIgnoreCase));
        bool demoMode = args.Any(a => string.Equals(a, "--demo", StringComparison.OrdinalIgnoreCase));
        string configPath = ResolveConfigPath(args);
        string logPath = Path.Combine(AppContext.BaseDirectory, "ssjj_overlay.log");

        using var logger = new AppLogger(logPath);
        logger.Info($"SsjjOverlay starting. configPath='{configPath}', checkOnly={checkOnly}, demoMode={demoMode}");

        if (demoMode)
        {
            return RunOfflineDemo(logger);
        }

        var validation = ConfigLoader.LoadAndValidate(configPath);
        foreach (var err in validation.Errors)
            logger.Error($"Config error: {err}");
        foreach (var warn in validation.Warnings)
            logger.Warn($"Config warning: {warn}");

        logger.Info($"Config validation summary: IsValid={validation.IsValid}, IsOffsetsReady={validation.IsOffsetsReady}");

        if (checkOnly)
        {
            logger.Info("Self-check completed (--check). Exiting cleanly.");
            return 0;
        }

        ApplicationConfiguration.Initialize();

        var snapshotBuffer = new SnapshotBuffer();
        var externalReader = new ExternalMemoryReader(logger);
        IGameDataProvider dataProvider = validation.IsOffsetsReady
            ? externalReader
            : new UnconfiguredDataProvider();

        var aimbot = new AimbotController();
        IAimInputSink aimInputSink = new SendInputAimSink(validation.Config.Aimbot.MaxDeltaPerTick);

        using var controller = new RuntimeController(
            validation,
            dataProvider,
            snapshotBuffer,
            aimbot,
            aimInputSink,
            logger);

        using var overlay = new OverlayWindow(
            snapshotBuffer,
            validation.Config.Esp.TargetFps,
            () => (
                validation.Config.Esp,
                controller.Phase.ToString(),
                controller.EspEnabled,
                controller.AimEnabled,
                externalReader.TargetMainWindowHandle));

        controller.ExitRequested += () =>
        {
            if (!overlay.IsDisposed && overlay.IsHandleCreated)
                overlay.BeginInvoke(overlay.Close);
        };

        controller.Start();
        Application.Run(overlay);

        logger.Info("SsjjOverlay exited cleanly.");
        return 0;
    }

    private static int RunOfflineDemo(AppLogger logger)
    {
        logger.Info("=== Offline Pipeline Regression (--demo) ===");
        const int width = 1920;
        const int height = 1080;

        // Build a known look-at + perspective projection matrix (column-vector convention -> IsRowMajor=false)
        var view = Matrix4x4.CreateLookAt(new Vector3(0, 1.7f, 0), new Vector3(0, 1.7f, 10f), Vector3.UnitY);
        var proj = Matrix4x4.CreatePerspectiveFieldOfView(MathF.PI / 3f, (float)width / height, 0.1f, 500f);
        var viewProj = view * proj;

        long now = Environment.TickCount64;
        var camera = new CameraState(viewProj, new Vector3(0, 1.7f, 0), 0f, 0f, IsRowMajor: false, IsValid: true, SampleTickMs: now);
        var local = new LocalPlayerState(1, TeamId.TeamA, 100f, Vector3.Zero, 0f, 0f, true, now);

        var entities = new List<EntityState>
        {
            // Enemy slightly to the right of crosshair, inside FOV
            new(101, TeamId.TeamB, 85f, 100f, new Vector3(0.5f, 0.0f, 12.0f), new Vector3(0.5f, 1.7f, 12.0f), true, false, now),
            // Teammate directly in front (should be ignored by Aimbot)
            new(102, TeamId.TeamA, 100f, 100f, new Vector3(0.0f, 0.0f, 10.0f), new Vector3(0.0f, 1.7f, 10.0f), true, false, now),
            // Enemy behind camera (should fail WorldToScreen)
            new(103, TeamId.TeamB, 100f, 100f, new Vector3(0.0f, 0.0f, -8.0f), new Vector3(0.0f, 1.7f, -8.0f), true, false, now)
        };

        var snapshot = new GameSnapshot(1, DateTime.UtcNow, now, true, "OfflineDemo", local, camera, entities);

        foreach (var e in entities)
        {
            bool ok = WorldToScreen.TryProject(e.HeadPosition, camera, width, height, out var sp);
            logger.Info($"WorldToScreen Entity={e.EntityId} Team={e.Team} Head={e.HeadPosition} -> Visible={ok}, Screen=({sp.X:0.0}, {sp.Y:0.0})");
        }

        var aimConfig = new AimbotConfig { FovPixels = 200f, SmoothFactor = 0.25f, TargetHead = true, IgnoreTeammates = true, MaxDeltaPerTick = 25f };
        var aimbot = new AimbotController();
        var step = aimbot.ComputeStep(snapshot, aimConfig, width, height, isActive: true);

        logger.Info($"Aimbot Step -> HasTarget={step.HasTarget}, TargetId={step.TargetEntityId}, Delta=({step.DeltaX:0.00}, {step.DeltaY:0.00}), DistPx={step.CrosshairDistancePx:0.00}");

        bool passed = step.HasTarget && step.TargetEntityId == 101 && MathF.Abs(step.DeltaX) > 0.01f;
        aimbot.Reset();
        logger.Info($"Offline Demo Regression Result: {(passed ? "PASS" : "FAIL")}");
        return passed ? 0 : 1;
    }

    private static string ResolveConfigPath(string[] args)
    {
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (string.Equals(args[i], "--config", StringComparison.OrdinalIgnoreCase))
                return args[i + 1];
        }

        string candidateVersioned = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "configs", "ssjj_1.0.1.698.json"));
        if (File.Exists(candidateVersioned))
            return candidateVersioned;

        return Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "configs", "ssjj_active.json"));
    }
}
