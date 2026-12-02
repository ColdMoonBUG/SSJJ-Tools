using System.Numerics;

namespace SsjjOverlay.Models;

public enum TeamId
{
    Unknown = 0,
    TeamA = 1,
    TeamB = 2
}

public sealed record EntityState(
    ulong EntityId,
    TeamId Team,
    float Health,
    float MaxHealth,
    Vector3 WorldPosition,
    Vector3 HeadPosition,
    bool IsAlive,
    bool IsLocalPlayer,
    long SampleTickMs);

public sealed record CameraState(
    Matrix4x4 ViewProjection,
    Vector3 Position,
    float PitchDegrees,
    float YawDegrees,
    bool IsRowMajor,
    bool IsValid,
    long SampleTickMs);

public sealed record LocalPlayerState(
    ulong EntityId,
    TeamId Team,
    float Health,
    Vector3 WorldPosition,
    float PitchDegrees,
    float YawDegrees,
    bool IsValid,
    long SampleTickMs);

public sealed record GameSnapshot(
    long SequenceNumber,
    DateTime TimestampUtc,
    long MonotonicTickMs,
    bool IsValid,
    string StatusReason,
    LocalPlayerState LocalPlayer,
    CameraState Camera,
    IReadOnlyList<EntityState> Entities)
{
    public static GameSnapshot Empty(string reason) => new(
        SequenceNumber: 0,
        TimestampUtc: DateTime.UtcNow,
        MonotonicTickMs: Environment.TickCount64,
        IsValid: false,
        StatusReason: reason,
        LocalPlayer: new LocalPlayerState(0, TeamId.Unknown, 0, Vector3.Zero, 0, 0, false, 0),
        Camera: new CameraState(Matrix4x4.Identity, Vector3.Zero, 0, 0, true, false, 0),
        Entities: Array.Empty<EntityState>());
}

/// <summary>
/// Thread-safe single-writer, multi-reader snapshot holder to avoid tearing between acquisition and render threads.
/// </summary>
public sealed class SnapshotBuffer
{
    private volatile GameSnapshot _current = GameSnapshot.Empty("Uninitialized");

    public GameSnapshot Latest => _current;

    public void Publish(GameSnapshot snapshot)
    {
        Interlocked.Exchange(ref _current, snapshot);
    }
}
