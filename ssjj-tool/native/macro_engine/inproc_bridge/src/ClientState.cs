using UnityEngine;

namespace SSJJMacro;

/// <summary>
/// Cached client-side runtime state published to the macro toolbar. Values are refreshed on the
/// Unity main thread (<see cref="BridgeController"/>.Update) and only read from the pipe thread,
/// so the Entitas context is never touched off the main thread.
///
/// State ids (mirror the toolbar / native engine):
///   1 = on ground           -> 0/1   (PlayerEntity.OnGround() -> move.OnGround)
///   2 = current weapon slot -> integer bag index, -1 when unknown
///                               (PlayerEntity.currentWeapon.Index; no CurrentWeaponComponent -> -1)
/// </summary>
public static class ClientState
{
    public const int StateGround = 1;
    public const int StateWeaponSlot = 2;

    private static volatile bool _ground;
    private static volatile int _weaponSlot = -1;

    public static int Ground => _ground ? 1 : 0;
    public static int WeaponSlot => _weaponSlot;

    public static void Refresh()
    {
        PlayerEntity player = ResolveSelfPlayer();
        if (player == null)
        {
            _ground = false;
            _weaponSlot = -1;
            return;
        }
        _ground = SafeOnGround(player);
        _weaponSlot = SafeWeaponSlot(player);
    }

    private static PlayerEntity ResolveSelfPlayer()
    {
        try
        {
            if (!Contexts.sharedInstance.player.isMyPlayer)
            {
                return null;
            }
            return Contexts.sharedInstance.player.myPlayerEntity;
        }
        catch
        {
            return null;
        }
    }

    private static bool SafeOnGround(PlayerEntity player)
    {
        try
        {
            return player.OnGround();
        }
        catch
        {
            return false;
        }
    }

    /// <summary>
    /// Current weapon bag/slot index. Verified against SSJJEntitas_Library:
    /// PlayerEntity.hasCurrentWeapon / currentWeapon (CurrentWeaponComponent) exposes the
    /// bag slot in <c>Index</c> (filled by AddCurrentWeapon/ReplaceCurrentWeapon). Note that
    /// PlayerEntity.GetCurrentWeaponSlot() returns the weapon id, not the slot, so it is not
    /// used here. Returns -1 while no weapon component exists (the STEP_WAIT_STATE step then
    /// simply times out and the macro continues).
    /// </summary>
    private static int SafeWeaponSlot(PlayerEntity player)
    {
        try
        {
            if (player.hasCurrentWeapon)
            {
                return player.currentWeapon.Index;
            }
        }
        catch
        {
            // fall through
        }
        return -1;
    }
}
