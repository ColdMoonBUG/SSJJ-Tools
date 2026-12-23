using UnityEngine;

namespace SSJJMacro;

/// <summary>
/// Mono-injector entry point (called as Entry.Load by the embedded injector, mirroring the
/// pattern of the reference payloads). Loads the input adapter, starts the named-pipe peer and
/// hosts the state refresher on a DontDestroyOnLoad GameObject.
/// </summary>
public static class Entry
{
    private const string GameObjectName = "[SSJJ.MacroBridge]";

    public static void Load()
    {
        if (Object.FindObjectOfType<BridgeController>() != null)
        {
            Debug.Log("[SSJJ.Macro] bridge already loaded.");
            return;
        }

        try
        {
            InputAdapter.Install();
        }
        catch (System.Exception ex)
        {
            Debug.LogError("[SSJJ.Macro] input adapter install failed: " + ex);
            return;
        }
        if (InputAdapter.Instance == null)
        {
            Debug.LogError("[SSJJ.Macro] input adapter unavailable (InputCollector not ready).");
            return;
        }

        PeerClient peer = new PeerClient();
        peer.Start();
        BridgeController.HostPeer = peer;

        GameObject host = new GameObject(GameObjectName);
        host.AddComponent<BridgeController>();
        Object.DontDestroyOnLoad(host);

        Debug.Log("[SSJJ.Macro] input adapter + named-pipe peer ready on " + PeerClient.PipeName);
    }

    public static void Unload()
    {
        BridgeController controller = Object.FindObjectOfType<BridgeController>();
        if (controller != null)
        {
            Object.DestroyImmediate(controller.gameObject);
        }
        InputAdapter.Uninstall();
        Debug.Log("[SSJJ.Macro] bridge unloaded.");
    }
}
