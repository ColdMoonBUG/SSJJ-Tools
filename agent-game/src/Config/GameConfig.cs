using System.Text.Json.Serialization;

namespace SsjjOverlay.Config;

public sealed class GameConfig
{
    [JsonPropertyName("schemaVersion")]
    public string SchemaVersion { get; set; } = "1.0";

    [JsonPropertyName("targetBuild")]
    public TargetBuildConfig TargetBuild { get; set; } = new();

    [JsonPropertyName("offsets")]
    public OffsetsConfig Offsets { get; set; } = new();

    [JsonPropertyName("esp")]
    public EspConfig Esp { get; set; } = new();

    [JsonPropertyName("aimbot")]
    public AimbotConfig Aimbot { get; set; } = new();

    [JsonPropertyName("hotkeys")]
    public HotkeyConfig Hotkeys { get; set; } = new();
}

public sealed class TargetBuildConfig
{
    [JsonPropertyName("gameName")]
    public string GameName { get; set; } = string.Empty;

    [JsonPropertyName("processName")]
    public string ProcessName { get; set; } = string.Empty;

    [JsonPropertyName("windowClassName")]
    public string? WindowClassName { get; set; }

    [JsonPropertyName("mainModuleName")]
    public string MainModuleName { get; set; } = string.Empty;

    [JsonPropertyName("mainModuleSha256")]
    public string MainModuleSha256 { get; set; } = string.Empty;

    [JsonPropertyName("architecture")]
    public string Architecture { get; set; } = string.Empty;

    [JsonPropertyName("buildVersion")]
    public string BuildVersion { get; set; } = string.Empty;
}

public sealed class OffsetsConfig
{
    [JsonPropertyName("matrixLayout")]
    public string MatrixLayout { get; set; } = "RowMajor";

    [JsonPropertyName("entityListRva")]
    public ulong? EntityListRva { get; set; }

    [JsonPropertyName("entityListPointerChain")]
    public long[]? EntityListPointerChain { get; set; }

    [JsonPropertyName("entityCountOffset")]
    public long? EntityCountOffset { get; set; }

    [JsonPropertyName("cameraMatrixRva")]
    public ulong? CameraMatrixRva { get; set; }

    [JsonPropertyName("cameraMatrixPointerChain")]
    public long[]? CameraMatrixPointerChain { get; set; }

    [JsonPropertyName("localPlayerRva")]
    public ulong? LocalPlayerRva { get; set; }

    [JsonPropertyName("localPlayerPointerChain")]
    public long[]? LocalPlayerPointerChain { get; set; }

    [JsonPropertyName("entityFields")]
    public EntityFieldOffsets EntityFields { get; set; } = new();
}

public sealed class EntityFieldOffsets
{
    [JsonPropertyName("team")]
    public long? Team { get; set; }

    [JsonPropertyName("health")]
    public long? Health { get; set; }

    [JsonPropertyName("maxHealth")]
    public long? MaxHealth { get; set; }

    [JsonPropertyName("worldPosition")]
    public long? WorldPosition { get; set; }

    [JsonPropertyName("headPosition")]
    public long? HeadPosition { get; set; }

    [JsonPropertyName("viewAngles")]
    public long? ViewAngles { get; set; }
}

public sealed class EspConfig
{
    [JsonPropertyName("enabledByDefault")]
    public bool EnabledByDefault { get; set; } = false;

    [JsonPropertyName("showBoxes")]
    public bool ShowBoxes { get; set; } = true;

    [JsonPropertyName("showHealthBar")]
    public bool ShowHealthBar { get; set; } = true;

    [JsonPropertyName("showDistance")]
    public bool ShowDistance { get; set; } = true;

    [JsonPropertyName("showTeammates")]
    public bool ShowTeammates { get; set; } = false;

    [JsonPropertyName("maxDistanceMeters")]
    public float MaxDistanceMeters { get; set; } = 150.0f;

    [JsonPropertyName("targetFps")]
    public int TargetFps { get; set; } = 60;
}

public sealed class AimbotConfig
{
    [JsonPropertyName("enabledByDefault")]
    public bool EnabledByDefault { get; set; } = false;

    [JsonPropertyName("fovPixels")]
    public float FovPixels { get; set; } = 120.0f;

    [JsonPropertyName("smoothFactor")]
    public float SmoothFactor { get; set; } = 0.25f;

    [JsonPropertyName("targetHead")]
    public bool TargetHead { get; set; } = true;

    [JsonPropertyName("ignoreTeammates")]
    public bool IgnoreTeammates { get; set; } = true;

    [JsonPropertyName("maxDeltaPerTick")]
    public float MaxDeltaPerTick { get; set; } = 25.0f;
}

public sealed class HotkeyConfig
{
    // Virtual-Key codes (Win32 VK_*). Defaults: F6=0x75, F7=0x76, F8=0x77, END=0x23, RBUTTON=0x02
    [JsonPropertyName("toggleEspVk")]
    public int ToggleEspVk { get; set; } = 0x75;

    [JsonPropertyName("toggleAimbotVk")]
    public int ToggleAimbotVk { get; set; } = 0x76;

    [JsonPropertyName("aimHoldVk")]
    public int AimHoldVk { get; set; } = 0x02;

    [JsonPropertyName("safeExitVk")]
    public int SafeExitVk { get; set; } = 0x23;
}
