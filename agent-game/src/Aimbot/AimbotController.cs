using System.Numerics;
using SsjjOverlay.Config;
using SsjjOverlay.Models;
using SsjjOverlay.Overlay;

namespace SsjjOverlay.Aimbot;

public sealed record AimStepOutput(
    bool HasTarget,
    ulong TargetEntityId,
    float DeltaX,
    float DeltaY,
    float CrosshairDistancePx);

public interface IAimInputSink
{
    void ApplyRelativeDelta(float dx, float dy);
    void ResetState();
}

public sealed class NullAimInputSink : IAimInputSink
{
    public void ApplyRelativeDelta(float dx, float dy) { }
    public void ResetState() { }
}

public sealed class AimbotController
{
    private ulong? _lockedTargetId;

    public AimStepOutput ComputeStep(
        GameSnapshot snapshot,
        AimbotConfig config,
        int viewportWidth,
        int viewportHeight,
        bool isActive)
    {
        if (!isActive || !snapshot.IsValid || !snapshot.Camera.IsValid || viewportWidth <= 0 || viewportHeight <= 0)
        {
            Reset();
            return new AimStepOutput(false, 0, 0, 0, 0);
        }

        var center = new Vector2(viewportWidth * 0.5f, viewportHeight * 0.5f);
        EntityState? bestTarget = null;
        Vector2 bestScreen = Vector2.Zero;
        float bestDist = config.FovPixels;

        foreach (var entity in snapshot.Entities)
        {
            if (!entity.IsAlive || entity.IsLocalPlayer)
                continue;

            if (config.IgnoreTeammates &&
                snapshot.LocalPlayer.IsValid &&
                entity.Team != TeamId.Unknown &&
                entity.Team == snapshot.LocalPlayer.Team)
                continue;

            Vector3 aimPoint = config.TargetHead ? entity.HeadPosition : entity.WorldPosition;
            if (!WorldToScreen.TryProject(aimPoint, snapshot.Camera, viewportWidth, viewportHeight, out var screenPos))
                continue;

            float distPx = Vector2.Distance(center, screenPos);
            if (distPx <= bestDist)
            {
                bestDist = distPx;
                bestTarget = entity;
                bestScreen = screenPos;
            }
        }

        if (bestTarget is null)
        {
            _lockedTargetId = null;
            return new AimStepOutput(false, 0, 0, 0, 0);
        }

        _lockedTargetId = bestTarget.EntityId;
        float smooth = Math.Clamp(config.SmoothFactor, 0.01f, 1.0f);
        float dx = Math.Clamp((bestScreen.X - center.X) * smooth, -config.MaxDeltaPerTick, config.MaxDeltaPerTick);
        float dy = Math.Clamp((bestScreen.Y - center.Y) * smooth, -config.MaxDeltaPerTick, config.MaxDeltaPerTick);

        return new AimStepOutput(true, bestTarget.EntityId, dx, dy, bestDist);
    }

    public void Reset()
    {
        _lockedTargetId = null;
    }

    public ulong? LockedTargetId => _lockedTargetId;
}
