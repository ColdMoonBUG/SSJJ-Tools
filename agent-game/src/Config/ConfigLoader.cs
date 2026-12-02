using System.Security.Cryptography;
using System.Text.Json;

namespace SsjjOverlay.Config;

public sealed record ConfigValidationResult(
    bool IsValid,
    bool IsOffsetsReady,
    GameConfig Config,
    IReadOnlyList<string> Errors,
    IReadOnlyList<string> Warnings);

public static class ConfigLoader
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNameCaseInsensitive = true,
        ReadCommentHandling = JsonCommentHandling.Skip,
        AllowTrailingCommas = true
    };

    public static ConfigValidationResult LoadAndValidate(string configPath)
    {
        var errors = new List<string>();
        var warnings = new List<string>();

        if (string.IsNullOrWhiteSpace(configPath) || !File.Exists(configPath))
        {
            errors.Add($"Config file not found: '{configPath}'. Entering safe-disabled mode.");
            return new ConfigValidationResult(false, false, new GameConfig(), errors, warnings);
        }

        GameConfig? config;
        try
        {
            var json = File.ReadAllText(configPath);
            config = JsonSerializer.Deserialize<GameConfig>(json, JsonOptions);
        }
        catch (Exception ex)
        {
            errors.Add($"Failed to parse config JSON: {ex.Message}");
            return new ConfigValidationResult(false, false, new GameConfig(), errors, warnings);
        }

        if (config is null)
        {
            errors.Add("Deserialized config is null.");
            return new ConfigValidationResult(false, false, new GameConfig(), errors, warnings);
        }

        // Validate target build identity
        if (string.IsNullOrWhiteSpace(config.TargetBuild.ProcessName))
            errors.Add("targetBuild.processName is required.");
        if (string.IsNullOrWhiteSpace(config.TargetBuild.MainModuleSha256))
            warnings.Add("targetBuild.mainModuleSha256 is empty; version mismatch protection is incomplete.");

        // Validate numeric ranges
        if (config.Esp.TargetFps is < 10 or > 240)
            errors.Add("esp.targetFps must be between 10 and 240.");
        if (config.Aimbot.FovPixels is <= 0 or > 2000)
            errors.Add("aimbot.fovPixels must be in (0, 2000].");
        if (config.Aimbot.SmoothFactor is <= 0 or > 1.0f)
            errors.Add("aimbot.smoothFactor must be in (0, 1.0].");

        // Validate whether verified offsets are populated (no hardcoded fallbacks allowed)
        bool offsetsReady =
            config.Offsets.EntityListRva.HasValue &&
            config.Offsets.CameraMatrixRva.HasValue &&
            config.Offsets.EntityFields.Health.HasValue &&
            config.Offsets.EntityFields.WorldPosition.HasValue;

        if (!offsetsReady)
        {
            warnings.Add("Required game offsets are not yet populated in config; acquisition remains safely disabled.");
        }

        return new ConfigValidationResult(
            IsValid: errors.Count == 0,
            IsOffsetsReady: errors.Count == 0 && offsetsReady,
            Config: config,
            Errors: errors,
            Warnings: warnings);
    }

    public static bool VerifyFileSha256(string filePath, string expectedSha256, out string actualSha256)
    {
        actualSha256 = string.Empty;
        if (string.IsNullOrWhiteSpace(expectedSha256) || !File.Exists(filePath))
            return false;

        using var stream = File.OpenRead(filePath);
        var hash = SHA256.HashData(stream);
        actualSha256 = Convert.ToHexString(hash);
        return string.Equals(actualSha256, expectedSha256.Trim(), StringComparison.OrdinalIgnoreCase);
    }
}
