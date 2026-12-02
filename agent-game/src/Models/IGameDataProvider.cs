using SsjjOverlay.Config;

namespace SsjjOverlay.Models;

public interface IGameDataProvider : IDisposable
{
    string ProviderName { get; }
    bool IsAttached { get; }
    bool TryAttach(GameConfig config, out string reason);
    void Detach();
    GameSnapshot ReadSnapshot();
}

/// <summary>
/// Default safe provider used until verified offsets and acquisition backend are supplied.
/// </summary>
public sealed class UnconfiguredDataProvider : IGameDataProvider
{
    private readonly string _reason;

    public UnconfiguredDataProvider(string reason = "Offsets not configured; awaiting verified runtime config.")
    {
        _reason = reason;
    }

    public string ProviderName => "UnconfiguredSafeProvider";
    public bool IsAttached => false;

    public bool TryAttach(GameConfig config, out string reason)
    {
        reason = _reason;
        return false;
    }

    public void Detach()
    {
    }

    public GameSnapshot ReadSnapshot() => GameSnapshot.Empty(_reason);

    public void Dispose()
    {
    }
}
