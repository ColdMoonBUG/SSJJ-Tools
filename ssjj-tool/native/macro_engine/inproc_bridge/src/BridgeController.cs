using UnityEngine;

namespace SSJJMacro;

/// <summary>
/// Unity component that runs on the main thread. It refreshes the cached runtime state
/// (ground / weapon slot) every frame and owns the pipe peer lifecycle.
/// </summary>
public sealed class BridgeController : MonoBehaviour
{
    public static PeerClient HostPeer { get; set; }

    private void Update()
    {
        ClientState.Refresh();
    }

    private void OnDestroy()
    {
        try
        {
            HostPeer?.Stop();
        }
        catch
        {
            // ignore
        }
        HostPeer = null;
        InputAdapter.Uninstall();
    }
}
