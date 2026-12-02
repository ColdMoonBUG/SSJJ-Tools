using System.Diagnostics;
using System.Numerics;
using System.Runtime.InteropServices;
using SsjjOverlay.Config;
using SsjjOverlay.Models;
using SsjjOverlay.Runtime;

namespace SsjjOverlay.Memory;

/// <summary>
/// Pure external read-only data provider using standard Win32 OpenProcess / ReadProcessMemory.
/// Safely degrades on ERROR_ACCESS_DENIED (5) or unconfigured offsets without attempting any bypass.
/// </summary>
public sealed class ExternalMemoryReader : IGameDataProvider
{
    private const uint PROCESS_VM_READ = 0x0010;
    private const uint PROCESS_QUERY_INFORMATION = 0x0400;
    private const int ERROR_ACCESS_DENIED = 5;

    private readonly AppLogger _logger;
    private IntPtr _processHandle = IntPtr.Zero;
    private int _targetPid;
    private ulong _mainModuleBase;
    private GameConfig? _activeConfig;
    private long _sequence;
    private string _lastStatus = "Not attached.";

    public ExternalMemoryReader(AppLogger logger)
    {
        _logger = logger;
    }

    public string ProviderName => "ExternalReadOnlyWin32Provider";
    public bool IsAttached => _processHandle != IntPtr.Zero;
    public IntPtr TargetMainWindowHandle { get; private set; } = IntPtr.Zero;

    public bool TryAttach(GameConfig config, out string reason)
    {
        Detach();
        _activeConfig = config;

        if (string.IsNullOrWhiteSpace(config.TargetBuild.ProcessName))
        {
            reason = "targetBuild.processName is empty.";
            _lastStatus = reason;
            return false;
        }

        string procNameNoExt = Path.GetFileNameWithoutExtension(config.TargetBuild.ProcessName);
        Process[] procs = Process.GetProcessesByName(procNameNoExt);
        if (procs.Length == 0)
        {
            reason = $"Target process '{procNameNoExt}' not running.";
            _lastStatus = reason;
            return false;
        }

        Process target = procs[0];
        _targetPid = target.Id;
        TargetMainWindowHandle = target.MainWindowHandle;

        _processHandle = OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, false, (uint)_targetPid);
        if (_processHandle == IntPtr.Zero)
        {
            int err = Marshal.GetLastWin32Error();
            reason = err == ERROR_ACCESS_DENIED
                ? $"Blocked by handle protection: OpenProcess(PID={_targetPid}) failed with Win32 ERROR_ACCESS_DENIED (5). Safe-degraded."
                : $"OpenProcess(PID={_targetPid}) failed with Win32 error {err}.";
            _lastStatus = reason;
            _logger.Warn(reason);
            DisposeProcesses(procs);
            return false;
        }

        // Enumerate main module base using standard .NET / Win32 API
        try
        {
            string wantedModule = string.IsNullOrWhiteSpace(config.TargetBuild.MainModuleName)
                ? config.TargetBuild.ProcessName
                : config.TargetBuild.MainModuleName;

            foreach (ProcessModule mod in target.Modules)
            {
                if (string.Equals(mod.ModuleName, wantedModule, StringComparison.OrdinalIgnoreCase))
                {
                    _mainModuleBase = (ulong)mod.BaseAddress.ToInt64();
                    break;
                }
            }
        }
        catch (Exception ex)
        {
            _logger.Warn($"Module enumeration restricted for PID={_targetPid}: {ex.Message}");
        }
        finally
        {
            DisposeProcesses(procs);
        }

        if (_mainModuleBase == 0)
        {
            reason = $"Attached PID={_targetPid}, but failed to resolve base address for module '{config.TargetBuild.MainModuleName}'.";
            _lastStatus = reason;
            Detach();
            return false;
        }

        reason = $"Attached read-only to PID={_targetPid}, moduleBase=0x{_mainModuleBase:X}.";
        _lastStatus = reason;
        return true;
    }

    public void Detach()
    {
        if (_processHandle != IntPtr.Zero)
        {
            CloseHandle(_processHandle);
            _processHandle = IntPtr.Zero;
        }
        _targetPid = 0;
        _mainModuleBase = 0;
        TargetMainWindowHandle = IntPtr.Zero;
    }

    public GameSnapshot ReadSnapshot()
    {
        if (!IsAttached || _activeConfig is null)
            return GameSnapshot.Empty(_lastStatus);

        var offsets = _activeConfig.Offsets;
        if (!offsets.CameraMatrixRva.HasValue || !offsets.EntityListRva.HasValue)
        {
            return GameSnapshot.Empty("Required RVA offsets are null in config; safe-disabled.");
        }

        long nowTick = Environment.TickCount64;
        ulong cameraAddr = _mainModuleBase + offsets.CameraMatrixRva.Value;
        if (offsets.CameraMatrixPointerChain is { Length: > 0 })
        {
            if (!TryResolvePointerChain(cameraAddr, offsets.CameraMatrixPointerChain, out cameraAddr))
                return GameSnapshot.Empty("Failed to resolve camera pointer chain.");
        }

        if (!TryReadMatrix4x4(cameraAddr, out Matrix4x4 viewProj))
        {
            int err = Marshal.GetLastWin32Error();
            return GameSnapshot.Empty($"ReadProcessMemory(CameraMatrix @ 0x{cameraAddr:X}) failed (Win32={err}).");
        }

        bool isRowMajor = !string.Equals(offsets.MatrixLayout, "ColumnMajor", StringComparison.OrdinalIgnoreCase);
        var camera = new CameraState(viewProj, Vector3.Zero, 0f, 0f, isRowMajor, true, nowTick);
        var localPlayer = new LocalPlayerState(0, TeamId.Unknown, 0f, Vector3.Zero, 0f, 0f, false, nowTick);

        // Entity list traversal requires verified entityListPointerChain + entityCountOffset + field offsets.
        var entities = new List<EntityState>();
        long seq = Interlocked.Increment(ref _sequence);

        return new GameSnapshot(
            SequenceNumber: seq,
            TimestampUtc: DateTime.UtcNow,
            MonotonicTickMs: nowTick,
            IsValid: true,
            StatusReason: "OK",
            LocalPlayer: localPlayer,
            Camera: camera,
            Entities: entities);
    }

    public bool TryResolvePointerChain(ulong baseAddress, long[] offsets, out ulong finalAddress)
    {
        finalAddress = baseAddress;
        foreach (long offset in offsets)
        {
            if (!TryReadUInt64(finalAddress, out ulong nextPtr) || nextPtr == 0)
            {
                finalAddress = 0;
                return false;
            }
            finalAddress = unchecked((ulong)((long)nextPtr + offset));
        }
        return finalAddress != 0;
    }

    public bool TryReadUInt64(ulong address, out ulong value)
    {
        value = 0;
        byte[] buffer = new byte[8];
        if (!ReadBytes(address, buffer))
            return false;
        value = BitConverter.ToUInt64(buffer, 0);
        return true;
    }

    public bool TryReadMatrix4x4(ulong address, out Matrix4x4 matrix)
    {
        matrix = Matrix4x4.Identity;
        byte[] buffer = new byte[64];
        if (!ReadBytes(address, buffer))
            return false;

        float[] f = new float[16];
        Buffer.BlockCopy(buffer, 0, f, 0, 64);
        matrix = new Matrix4x4(
            f[0], f[1], f[2], f[3],
            f[4], f[5], f[6], f[7],
            f[8], f[9], f[10], f[11],
            f[12], f[13], f[14], f[15]);
        return true;
    }

    private bool ReadBytes(ulong address, byte[] buffer)
    {
        if (_processHandle == IntPtr.Zero)
            return false;

        return ReadProcessMemory(_processHandle, (IntPtr)address, buffer, (UIntPtr)buffer.Length, out UIntPtr bytesRead)
               && (int)bytesRead == buffer.Length;
    }

    private static void DisposeProcesses(Process[] procs)
    {
        foreach (var p in procs)
            p.Dispose();
    }

    public void Dispose()
    {
        Detach();
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, uint dwProcessId);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool ReadProcessMemory(
        IntPtr hProcess,
        IntPtr lpBaseAddress,
        [Out] byte[] lpBuffer,
        UIntPtr nSize,
        out UIntPtr lpNumberOfBytesRead);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CloseHandle(IntPtr hObject);
}
