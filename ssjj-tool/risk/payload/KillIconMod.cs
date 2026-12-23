using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Reflection.Emit;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;

namespace System.Configuration.Internal
{
    /// <summary>
    /// 击杀图标全解锁与自定义击杀图标（纯客户端本地显示，零上行网络包）。
    ///
    /// 4 个槽位（normal / headshot / knife / special）各自独立支持：
    ///   - 官方图标 codeName：写入 GameBootConfig.SelfKillNormal/HeadShot/Knife/Special，
    ///     账号未解锁的限定/传奇击杀图标也能直接加载显示；
    ///   - 自定义图片 code（以 custom_ 开头）：从 %LOCALAPPDATA%\ssjj-toolbox\custom_kill_icons\<code>.png
    ///     构建 Unity Sprite / Texture2D 并按槽位独立替换 SelfKillTempData.KillImage。
    /// </summary>
    internal static class KillIconMod
    {
        private const uint PAGE_EXECUTE_READWRITE = 0x40;
        private static readonly BindingFlags All = BindingFlags.Public | BindingFlags.NonPublic |
                                                   BindingFlags.Instance | BindingFlags.Static;
        private static readonly string ToolboxDir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "ssjj-toolbox");
        private static readonly string ConfigPath = Path.Combine(ToolboxDir, "kill_icon_mod.json");
        private static readonly string CustomDir = Path.Combine(ToolboxDir, "custom_kill_icons");

        private static readonly object _cfgLock = new object();
        private static readonly object _hookLock = new object();
        private static readonly List<Delegate> _pinned = new List<Delegate>();

        private static bool _started;
        private static volatile bool _restored;
        private static volatile bool _bootApplied;
        private static volatile bool _gameBootReady;
        private static volatile bool _gameBootSyncedOnce;
        private static volatile bool _hookInstalled;
        private static int _lastCheckTick;

        private static DateTime _cfgMtime = DateTime.MinValue;
        private static bool _cfgLoadedOnce;
        private static volatile bool _enabled;
        private static volatile string _normal = "";
        private static volatile string _headshot = "";
        private static volatile string _knife = "";
        private static volatile string _special = "";
        private static Dictionary<string, string> _customPaths =
            new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

        private sealed class CachedAsset
        {
            public object Sprite;
            public object Texture;
            public string Path;
            public DateTime Mtime;
        }
        private static readonly Dictionary<string, CachedAsset> _assetCache =
            new Dictionary<string, CachedAsset>(StringComparer.OrdinalIgnoreCase);

        private sealed class FactoryHookEntry
        {
            public IntPtr Src;
            public byte[] Orig;
            public byte[] Jmp;
            public Func<object[], object> InvokeOrig;
            public string Signature;
        }
        private static readonly List<FactoryHookEntry> _factoryHooks = new List<FactoryHookEntry>();
        private static bool _tempDiagLogged;
        private static bool _bootMissLogged;
        private static bool _bootHitLogged;
        private static readonly List<KeyValuePair<IntPtr, byte[]>> _bootHooks =
            new List<KeyValuePair<IntPtr, byte[]>>();
        private static FieldInfo[] _bootBackingFields = new FieldInfo[4];
        private static Type _bootType;

        // TplManager.Instance.GameBootConfig 运行时热同步状态
        private static Type _tplManagerType;
        private static Type _gameBootType;
        private static bool _origGameBootCaptured;
        private static readonly string[] _origGameBootVals = new string[4];
        private static FieldInfo[] _gameBootBackingFields = new FieldInfo[4];
        private static bool _gameBootGetterHooked;

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool VirtualProtect(IntPtr address, UIntPtr size, uint newProtect, out uint oldProtect);

        public static void Start()
        {
            if (_started || IntPtr.Size != 8) return;
            _started = true;
            try
            {
                RefreshConfigCore(Environment.TickCount, true);
                Thread t = new Thread(InstallWhenReady);
                t.IsBackground = true;
                t.Name = "SsjjKillIconInit";
                t.Start();
            }
            catch (Exception ex)
            {
                Loader.Log("[killicon] 启动失败: " + ex.Message);
            }
        }

        private static void InstallWhenReady()
        {
            for (int i = 0; i < 240 && !_restored; i++)
            {
                try
                {
                    if (!_bootApplied)
                        _bootApplied = TryApplyBootConfig();
                    if (!_hookInstalled)
                        _hookInstalled = TryHookSelfKillFactory();
                    if (!_gameBootReady)
                        _gameBootReady = SyncGameBootConfig(false);
                    if (_bootApplied && _hookInstalled && _gameBootReady) return;
                }
                catch (Exception ex)
                {
                    if (i == 0) Loader.Log("[killicon] 初始化重试中: " + ex.Message);
                }
                Thread.Sleep(250);
            }
        }

        /// <summary>由 KillFeedSimulator.OnHandle 在每次击杀前同步调用，零额外常驻线程实现局内即时热重载。</summary>
        public static void OnKillEvent()
        {
            if (_restored) return;
            try
            {
                bool changed = RefreshConfigCore(Environment.TickCount, true);
                if (changed || !_gameBootSyncedOnce)
                {
                    SyncGameBootConfig(false);
                    if (changed) InvalidateSelfKillCaches();
                }
            }
            catch { }
        }

        private static Type FindType(string fullName)
        {
            foreach (Assembly asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                try
                {
                    Type t = asm.GetType(fullName, false);
                    if (t != null) return t;
                }
                catch { }
            }
            return null;
        }

        private static bool IsCustomCode(string code)
        {
            return !string.IsNullOrEmpty(code) &&
                   code.StartsWith("custom_", StringComparison.OrdinalIgnoreCase);
        }

        private static Type FindTypeByShortName(string shortName)
        {
            foreach (Assembly asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                try
                {
                    Type[] types = asm.GetTypes();
                    for (int i = 0; i < types.Length; i++)
                    {
                        if (types[i] != null && types[i].Name == shortName)
                            return types[i];
                    }
                }
                catch { }
            }
            return null;
        }

        public static string ResolveBootSelfKill(object bootCfg, int slot)
        {
            string orig = "";
            try
            {
                if (bootCfg != null && slot >= 0 && slot < 4)
                {
                    FieldInfo f = _bootBackingFields[slot];
                    if (f != null) orig = (f.GetValue(bootCfg) as string) ?? "";
                }
                RefreshConfigIfDue();
                if (!_enabled || _restored) return orig;
                string target = slot == 0 ? _normal : (slot == 1 ? _headshot : (slot == 2 ? _knife : _special));
                if (!string.IsNullOrEmpty(target) && !IsCustomCode(target))
                {
                    if (!_bootHitLogged)
                    {
                        _bootHitLogged = true;
                        Loader.Log("[killicon] BootConfigData 击杀图标首次命中: slot=" + slot + " -> " + target);
                    }
                    return target;
                }
            }
            catch { }
            return orig;
        }

        private static bool InstallBootGetterHook(Type bootType, string propName, string backingFieldName, int slot)
        {
            MethodInfo mGet = bootType.GetMethod("get_" + propName, BindingFlags.Public | BindingFlags.Instance, null, Type.EmptyTypes, null);
            if (mGet == null || mGet.ReturnType != typeof(string)) return false;
            _bootBackingFields[slot] = bootType.GetField(backingFieldName, All);

            MethodInfo helper = typeof(KillIconMod).GetMethod(nameof(ResolveBootSelfKill), BindingFlags.Public | BindingFlags.Static);
            if (helper == null) return false;

            DynamicMethod dm = new DynamicMethod("SsjjBootKill_" + slot, typeof(string), new[] { bootType }, typeof(KillIconMod).Module, true);
            ILGenerator il = dm.GetILGenerator();
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldc_I4, slot);
            il.Emit(OpCodes.Call, helper);
            il.Emit(OpCodes.Ret);
            Delegate del = dm.CreateDelegate(typeof(Func<,>).MakeGenericType(bootType, typeof(string)));
            _pinned.Add(del);
            RuntimeHelpers.PrepareMethod(del.Method.MethodHandle);
            IntPtr dst = del.Method.MethodHandle.GetFunctionPointer();

            RuntimeHelpers.PrepareMethod(mGet.MethodHandle);
            IntPtr src = mGet.MethodHandle.GetFunctionPointer();
            if (src == IntPtr.Zero || dst == IntPtr.Zero) return false;
            byte[] orig = new byte[12];
            Marshal.Copy(src, orig, 0, 12);
            byte[] jmp = new byte[12];
            jmp[0] = 0x48; jmp[1] = 0xB8;
            Buffer.BlockCopy(BitConverter.GetBytes(dst.ToInt64()), 0, jmp, 2, 8);
            jmp[10] = 0xFF; jmp[11] = 0xE0;
            if (!WriteBytes(src, jmp)) return false;
            _bootHooks.Add(new KeyValuePair<IntPtr, byte[]>(src, orig));
            return true;
        }

        private static bool TryApplyBootConfig()
        {
            lock (_hookLock)
            {
                if (_bootApplied || _restored) return true;
                RefreshConfigIfDue();
                Type tBoot = FindType("NetData.BootConfigData") ?? FindTypeByShortName("BootConfigData");
                if (tBoot == null)
                {
                    if (!_bootMissLogged)
                    {
                        _bootMissLogged = true;
                        Loader.Log("[killicon] 未找到 NetData.BootConfigData，等待后续重试");
                    }
                    return false;
                }
                _bootType = tBoot;
                int ok = 0;
                if (InstallBootGetterHook(tBoot, "SelfKillNormal", "_selfKillNormal", 0)) ok++;
                if (InstallBootGetterHook(tBoot, "SelfKillHeadshot", "_selfKillHeadshot", 1)) ok++;
                if (InstallBootGetterHook(tBoot, "SelfKillKnife", "_selfKillKnife", 2)) ok++;
                if (InstallBootGetterHook(tBoot, "SelfKillSpecial", "_selfKillSpecial", 3)) ok++;
                if (ok > 0)
                {
                    Loader.Log("[killicon] 已安装 NetData.BootConfigData 击杀图标直钩 (" + ok + "/4)");
                    return true;
                }
                return false;
            }
        }

        private static readonly string[][] SlotMemberNames = new string[][]
        {
            new[] { "SelfKillNormal", "_selfKillNormal", "selfKillNormal" },
            new[] { "SelfKillHeadshot", "SelfKillHeadShot", "_selfKillHeadshot", "_selfKillHeadShot", "selfKillHeadshot", "selfKillHeadShot" },
            new[] { "SelfKillKnife", "_selfKillKnife", "selfKillKnife" },
            new[] { "SelfKillSpecial", "_selfKillSpecial", "selfKillSpecial" },
        };

        private static string GetSlotTarget(int slot)
        {
            return slot == 0 ? _normal : (slot == 1 ? _headshot : (slot == 2 ? _knife : _special));
        }

        public static string ResolveGameBootSelfKill(object gbc, int slot)
        {
            string orig = (slot >= 0 && slot < 4) ? (_origGameBootVals[slot] ?? "") : "";
            try
            {
                if (gbc != null && slot >= 0 && slot < 4 && _gameBootBackingFields[slot] != null)
                {
                    string fv = _gameBootBackingFields[slot].GetValue(gbc) as string;
                    if (fv != null) orig = fv;
                }
                RefreshConfigIfDue();
                if (!_enabled || _restored) return orig;
                string target = GetSlotTarget(slot);
                if (!string.IsNullOrEmpty(target) && !IsCustomCode(target))
                    return target;
            }
            catch { }
            return orig;
        }

        private static object GetGameBootConfigInstance()
        {
            try
            {
                if (_tplManagerType == null)
                    _tplManagerType = FindTypeByShortName("TplManager");
                if (_tplManagerType == null) return null;

                object inst = null;
                PropertyInfo pInst = _tplManagerType.GetProperty("Instance", All);
                if (pInst != null) inst = pInst.GetValue(null, null);
                if (inst == null)
                {
                    FieldInfo fInst = _tplManagerType.GetField("Instance", All) ?? _tplManagerType.GetField("_instance", All);
                    if (fInst != null) inst = fInst.GetValue(null);
                }
                if (inst == null) return null;

                PropertyInfo pGbc = _tplManagerType.GetProperty("GameBootConfig", All);
                if (pGbc != null)
                {
                    object v = pGbc.GetValue(inst, null);
                    if (v != null) return v;
                }
                FieldInfo fGbc = _tplManagerType.GetField("GameBootConfig", All) ?? _tplManagerType.GetField("_gameBootConfig", All);
                if (fGbc != null) return fGbc.GetValue(inst);
            }
            catch { }
            return null;
        }

        private static string ReadSlotString(Type t, object target, int slot)
        {
            foreach (string name in SlotMemberNames[slot])
            {
                FieldInfo f = t.GetField(name, All);
                if (f != null && f.FieldType == typeof(string))
                    return (f.GetValue(target) as string) ?? "";
            }
            foreach (string name in SlotMemberNames[slot])
            {
                PropertyInfo p = t.GetProperty(name, All);
                if (p != null && p.CanRead && p.PropertyType == typeof(string))
                    return (p.GetValue(target, null) as string) ?? "";
            }
            return "";
        }

        private static bool WriteSlotString(Type t, object target, int slot, string value)
        {
            bool wrote = false;
            foreach (string name in SlotMemberNames[slot])
            {
                FieldInfo f = t.GetField(name, All);
                if (f != null && f.FieldType == typeof(string))
                {
                    f.SetValue(target, value);
                    wrote = true;
                }
            }
            foreach (string name in SlotMemberNames[slot])
            {
                PropertyInfo p = t.GetProperty(name, All);
                if (p != null && p.CanWrite && p.PropertyType == typeof(string))
                {
                    p.SetValue(target, value, null);
                    wrote = true;
                }
            }
            return wrote;
        }

        private static bool SyncGameBootConfig(bool forceRestore)
        {
            try
            {
                object gbc = GetGameBootConfigInstance();
                if (gbc == null) return false;
                Type t = gbc.GetType();
                _gameBootType = t;

                if (!_origGameBootCaptured)
                {
                    for (int s = 0; s < 4; s++)
                        _origGameBootVals[s] = ReadSlotString(t, gbc, s);
                    _origGameBootCaptured = true;
                }

                // 若 GameBootConfig 与 NetData.BootConfigData 不是同一个类型且有属性 getter，也挂上直钩
                if (!_gameBootGetterHooked && !forceRestore && !_restored && t != _bootType)
                {
                    lock (_hookLock)
                    {
                        if (!_gameBootGetterHooked && !_restored)
                        {
                            _gameBootGetterHooked = true;
                            int hooked = 0;
                            for (int s = 0; s < 4; s++)
                            {
                                foreach (string name in SlotMemberNames[s])
                                {
                                    MethodInfo mGet = t.GetMethod("get_" + name, BindingFlags.Public | BindingFlags.Instance, null, Type.EmptyTypes, null);
                                    if (mGet == null || mGet.ReturnType != typeof(string)) continue;
                                    foreach (string fn in SlotMemberNames[s])
                                    {
                                        FieldInfo bf = t.GetField(fn, All);
                                        if (bf != null && bf.FieldType == typeof(string)) { _gameBootBackingFields[s] = bf; break; }
                                    }
                                    if (InstallGameBootGetterHook(t, mGet, s)) { hooked++; break; }
                                }
                            }
                            if (hooked > 0)
                                Loader.Log("[killicon] 已安装 GameBootConfig 击杀图标热重载直钩 (" + hooked + "/4)");
                        }
                    }
                }

                string[] applied = new string[4];
                int written = 0;
                for (int s = 0; s < 4; s++)
                {
                    string target = GetSlotTarget(s);
                    string val = (forceRestore || !_enabled || string.IsNullOrEmpty(target) || IsCustomCode(target))
                        ? (_origGameBootVals[s] ?? "")
                        : target;
                    applied[s] = val;
                    if (WriteSlotString(t, gbc, s, val)) written++;
                }
                _gameBootSyncedOnce = true;
                if (written > 0)
                {
                    Loader.Log("[killicon] " + (forceRestore ? "已还原" : "已热同步") +
                               " GameBootConfig 击杀图标: N=" + applied[0] +
                               " H=" + applied[1] + " K=" + applied[2] + " S=" + applied[3]);
                }
                return true;
            }
            catch { return false; }
        }

        private static bool InstallGameBootGetterHook(Type gbcType, MethodInfo mGet, int slot)
        {
            MethodInfo helper = typeof(KillIconMod).GetMethod(nameof(ResolveGameBootSelfKill), BindingFlags.Public | BindingFlags.Static);
            if (helper == null) return false;
            DynamicMethod dm = new DynamicMethod("SsjjGbcKill_" + slot, typeof(string), new[] { gbcType }, typeof(KillIconMod).Module, true);
            ILGenerator il = dm.GetILGenerator();
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldc_I4, slot);
            il.Emit(OpCodes.Call, helper);
            il.Emit(OpCodes.Ret);
            Delegate del = dm.CreateDelegate(typeof(Func<,>).MakeGenericType(gbcType, typeof(string)));
            _pinned.Add(del);
            RuntimeHelpers.PrepareMethod(del.Method.MethodHandle);
            IntPtr dst = del.Method.MethodHandle.GetFunctionPointer();

            RuntimeHelpers.PrepareMethod(mGet.MethodHandle);
            IntPtr src = mGet.MethodHandle.GetFunctionPointer();
            if (src == IntPtr.Zero || dst == IntPtr.Zero) return false;
            byte[] orig = new byte[12];
            Marshal.Copy(src, orig, 0, 12);
            byte[] jmp = new byte[12];
            jmp[0] = 0x48; jmp[1] = 0xB8;
            Buffer.BlockCopy(BitConverter.GetBytes(dst.ToInt64()), 0, jmp, 2, 8);
            jmp[10] = 0xFF; jmp[11] = 0xE0;
            if (!WriteBytes(src, jmp)) return false;
            _bootHooks.Add(new KeyValuePair<IntPtr, byte[]>(src, orig));
            return true;
        }

        private static void InvalidateSelfKillCaches()
        {
            try
            {
                Type tFactory = FindType("Assets.Sources.Info.Weapon.Logic.SelfKillLogic.WeaponSelfKillInfoFactory");
                if (tFactory == null) return;
                object inst = null;
                PropertyInfo pInst = tFactory.GetProperty("Instance", All);
                if (pInst != null) inst = pInst.GetValue(null, null);
                if (inst == null)
                {
                    FieldInfo fInst = tFactory.GetField("Instance", All) ?? tFactory.GetField("_instance", All);
                    if (fInst != null) inst = fInst.GetValue(null);
                }

                int cleared = 0;
                foreach (FieldInfo f in tFactory.GetFields(All))
                {
                    if (!typeof(System.Collections.IDictionary).IsAssignableFrom(f.FieldType)) continue;
                    string fn = (f.Name + " " + f.FieldType.FullName).ToLowerInvariant();
                    if (!fn.Contains("kill") && !fn.Contains("temp") && !fn.Contains("cache") && !fn.Contains("dic"))
                        continue;
                    object targetObj = f.IsStatic ? null : inst;
                    if (!f.IsStatic && targetObj == null) continue;
                    System.Collections.IDictionary dict = f.GetValue(targetObj) as System.Collections.IDictionary;
                    if (dict != null && dict.Count > 0)
                    {
                        cleared += dict.Count;
                        dict.Clear();
                    }
                }
                if (cleared > 0)
                    Loader.Log("[killicon] 已清空击杀图标缓存 (" + cleared + " 条)，下次击杀即刻生效");
            }
            catch { }
        }

        private static void SetStringFieldOrProp(Type t, object target, string name, string value)
        {
            FieldInfo f = t.GetField(name, All);
            if (f != null && f.FieldType == typeof(string))
            {
                f.SetValue(target, value);
                return;
            }
            PropertyInfo p = t.GetProperty(name, All);
            if (p != null && p.CanWrite && p.PropertyType == typeof(string))
                p.SetValue(target, value, null);
        }

        private static Type GetFuncGenericDef(int paramCount)
        {
            switch (paramCount)
            {
                case 0: return typeof(Func<>);
                case 1: return typeof(Func<,>);
                case 2: return typeof(Func<,,>);
                case 3: return typeof(Func<,,,>);
                case 4: return typeof(Func<,,,,>);
                case 5: return typeof(Func<,,,,,>);
                case 6: return typeof(Func<,,,,,,>);
                case 7: return typeof(Func<,,,,,,,>);
                default: return null;
            }
        }

        private static bool TryHookSelfKillFactory()
        {
            lock (_hookLock)
            {
                if (_hookInstalled || _restored) return true;
                Type tFactory = FindType("Assets.Sources.Info.Weapon.Logic.SelfKillLogic.WeaponSelfKillInfoFactory");
                if (tFactory == null) return false;

                int hooked = 0;
                foreach (MethodInfo m in tFactory.GetMethods(All))
                {
                    if (m.Name != "GetSelfKillTempData" || m.IsStatic || m.ReturnType == typeof(void)) continue;
                    ParameterInfo[] tps = m.GetParameters();
                    if (tps.Length > 6) continue;
                    bool hasByRef = false;
                    for (int i = 0; i < tps.Length; i++)
                        if (tps[i].ParameterType.IsByRef) { hasByRef = true; break; }
                    if (hasByRef) continue;

                    RuntimeHelpers.PrepareMethod(m.MethodHandle);
                    IntPtr src = m.MethodHandle.GetFunctionPointer();
                    if (src == IntPtr.Zero) continue;

                    byte[] orig = new byte[12];
                    Marshal.Copy(src, orig, 0, 12);

                    Type[] sig = new Type[tps.Length + 1];
                    sig[0] = tFactory;
                    for (int i = 0; i < tps.Length; i++) sig[i + 1] = tps[i].ParameterType;

                    int hookIdx = _factoryHooks.Count;
                    Func<object[], object> invOrig = BuildOriginalCaller(m, sig, hookIdx);
                    IntPtr dst = BuildHookEntry(m.ReturnType, sig, hookIdx);
                    if (dst == IntPtr.Zero) continue;

                    byte[] jmp = new byte[12];
                    jmp[0] = 0x48;
                    jmp[1] = 0xB8;
                    Buffer.BlockCopy(BitConverter.GetBytes(dst.ToInt64()), 0, jmp, 2, 8);
                    jmp[10] = 0xFF;
                    jmp[11] = 0xE0;

                    if (!WriteBytes(src, jmp)) continue;

                    _factoryHooks.Add(new FactoryHookEntry
                    {
                        Src = src,
                        Orig = orig,
                        Jmp = jmp,
                        InvokeOrig = invOrig,
                        Signature = "argc=" + tps.Length,
                    });
                    hooked++;
                }

                if (hooked > 0)
                {
                    _hookInstalled = true;
                    Loader.Log("[killicon] 已挂接 WeaponSelfKillInfoFactory.GetSelfKillTempData (" + hooked + " 个重载)");
                    return true;
                }
                return false;
            }
        }

        private static Func<object[], object> BuildOriginalCaller(MethodInfo target, Type[] sig, int hookIdx)
        {
            DynamicMethod dm = new DynamicMethod(
                "SsjjKillIconOrig_" + hookIdx, typeof(object), new[] { typeof(object[]) },
                typeof(KillIconMod).Module, true);
            ILGenerator il = dm.GetILGenerator();
            for (int i = 0; i < sig.Length; i++)
            {
                il.Emit(OpCodes.Ldarg_0);
                il.Emit(OpCodes.Ldc_I4, i);
                il.Emit(OpCodes.Ldelem_Ref);
                if (sig[i].IsValueType) il.Emit(OpCodes.Unbox_Any, sig[i]);
                else if (sig[i] != typeof(object)) il.Emit(OpCodes.Castclass, sig[i]);
            }
            il.Emit(OpCodes.Call, target);
            if (target.ReturnType.IsValueType) il.Emit(OpCodes.Box, target.ReturnType);
            il.Emit(OpCodes.Ret);
            Func<object[], object> d = (Func<object[], object>)dm.CreateDelegate(typeof(Func<object[], object>));
            _pinned.Add(d);
            return d;
        }

        private static IntPtr BuildHookEntry(Type retType, Type[] sig, int hookIdx)
        {
            MethodInfo mOn = typeof(KillIconMod).GetMethod("OnGetSelfKillTempData", All);
            if (mOn == null) return IntPtr.Zero;
            Type funcDef = GetFuncGenericDef(sig.Length);
            if (funcDef == null) return IntPtr.Zero;

            DynamicMethod dm = new DynamicMethod(
                "SsjjKillIconHook_" + hookIdx, retType, sig, typeof(KillIconMod).Module, true);
            ILGenerator il = dm.GetILGenerator();
            il.Emit(OpCodes.Ldc_I4, hookIdx);
            il.Emit(OpCodes.Ldc_I4, sig.Length);
            il.Emit(OpCodes.Newarr, typeof(object));
            for (int i = 0; i < sig.Length; i++)
            {
                il.Emit(OpCodes.Dup);
                il.Emit(OpCodes.Ldc_I4, i);
                il.Emit(OpCodes.Ldarg, i);
                if (sig[i].IsValueType) il.Emit(OpCodes.Box, sig[i]);
                il.Emit(OpCodes.Stelem_Ref);
            }
            il.Emit(OpCodes.Call, mOn);
            if (retType.IsValueType) il.Emit(OpCodes.Unbox_Any, retType);
            else if (retType != typeof(object)) il.Emit(OpCodes.Castclass, retType);
            il.Emit(OpCodes.Ret);

            Type[] delArgs = new Type[sig.Length + 1];
            Array.Copy(sig, delArgs, sig.Length);
            delArgs[sig.Length] = retType;
            Type delType = funcDef.MakeGenericType(delArgs);
            Delegate d = dm.CreateDelegate(delType);
            _pinned.Add(d);
            RuntimeHelpers.PrepareMethod(d.Method.MethodHandle);
            return d.Method.MethodHandle.GetFunctionPointer();
        }

        /// <summary>从 GetSelfKillTempData 参数推断当前触发的是哪类击杀槽位（1普通/2爆头/3近战/4特殊）。</summary>
        private static string ResolveSlotCode(object[] args)
        {
            if (args != null)
            {
                // 优先检查字符串/bool 参数特征
                for (int i = 1; i < args.Length; i++)
                {
                    object a = args[i];
                    if (a == null) continue;
                    string s = a.ToString() ?? "";
                    if (a is Enum)
                    {
                        string sl = s.ToLowerInvariant();
                        if (sl.Contains("head")) return _headshot;
                        if (sl.Contains("knife") || sl.Contains("melee")) return _knife;
                        if (sl.Contains("special") || sl.Contains("grenade") || sl.Contains("skill")) return _special;
                    }
                    else if (a is int)
                    {
                        int v = (int)a;
                        if (v == 1) return _normal;
                        if (v == 2) return _headshot;
                        if (v == 3) return _knife;
                        if (v == 4) return _special;
                    }
                    else if (a is string && s.Length > 0)
                    {
                        string sl = s.ToLowerInvariant();
                        if (sl.Contains("headshot")) return _headshot;
                        if (sl.Contains("knife")) return _knife;
                        if (sl.Contains("special")) return _special;
                    }
                }
            }
            return _normal;
        }

        public static object OnGetSelfKillTempData(int hookIdx, object[] args)
        {
            string overrideCode = "";
            try
            {
                bool changed = RefreshConfigCore(Environment.TickCount, true);
                if (changed) SyncGameBootConfig(false);
                if (_enabled && !_restored)
                {
                    overrideCode = ResolveSlotCode(args);
                    // 官方击杀图标：在调用原方法前直接替换入参中的图标代号字符串，确保无需重启对局也生效
                    if (!string.IsNullOrEmpty(overrideCode) && !IsCustomCode(overrideCode) && args != null)
                    {
                        for (int i = 1; i < args.Length; i++)
                        {
                            string s = args[i] as string;
                            if (!string.IsNullOrEmpty(s) && s.Length >= 3)
                            {
                                args[i] = overrideCode;
                                break;
                            }
                        }
                    }
                }
            }
            catch { }

            object res = null;
            lock (_hookLock)
            {
                if (hookIdx >= 0 && hookIdx < _factoryHooks.Count)
                {
                    FactoryHookEntry entry = _factoryHooks[hookIdx];
                    if (entry != null && entry.Src != IntPtr.Zero && entry.Orig != null && entry.InvokeOrig != null)
                    {
                        WriteBytes(entry.Src, entry.Orig);
                        try
                        {
                            res = entry.InvokeOrig(args);
                        }
                        finally
                        {
                            if (!_restored && _hookInstalled && entry.Jmp != null)
                                WriteBytes(entry.Src, entry.Jmp);
                        }
                    }
                }
            }

            try
            {
                if (!_tempDiagLogged && args != null)
                {
                    _tempDiagLogged = true;
                    string[] sig = new string[Math.Max(0, args.Length - 1)];
                    for (int i = 1; i < args.Length; i++)
                        sig[i - 1] = args[i] == null ? "null" : args[i].GetType().Name + "=" + args[i];
                    Loader.Log("[killicon] GetSelfKillTempData 首次命中: args=[" + string.Join(", ", sig) + "] override=" + overrideCode + " res=" + (res == null ? "null" : res.GetType().Name));
                }
                if (!_enabled || _restored || res == null) return res;
                if (IsCustomCode(overrideCode))
                    ApplyCustomImageToTempData(res, overrideCode);
            }
            catch (Exception ex)
            {
                Loader.Log("[killicon] 处理自定义击杀图标异常: " + ex.Message);
            }
            return res;
        }

        private static void ApplyCustomImageToTempData(object tempData, string code)
        {
            object sprite;
            object tex;
            if (!GetOrLoadCustomAssets(code, out sprite, out tex)) return;

            Type t = tempData.GetType();
            FieldInfo fImg = t.GetField("KillImage", All);
            if (fImg == null) return;

            Type ft = fImg.FieldType;
            if (ft.IsArray)
            {
                Type elem = ft.GetElementType();
                object item = (elem.Name == "Sprite") ? sprite : tex;
                if (item != null)
                {
                    Array arr = Array.CreateInstance(elem, 1);
                    arr.SetValue(item, 0);
                    fImg.SetValue(tempData, arr);
                }
            }
            else if (ft.Name == "Sprite" && sprite != null)
            {
                fImg.SetValue(tempData, sprite);
            }
            else if (ft.Name == "Texture2D" && tex != null)
            {
                fImg.SetValue(tempData, tex);
            }
            else if (ft.IsGenericType)
            {
                Type[] ga = ft.GetGenericArguments();
                if (ga.Length == 1)
                {
                    object item = (ga[0].Name == "Sprite") ? sprite : tex;
                    if (item != null)
                    {
                        object list = Activator.CreateInstance(ft);
                        MethodInfo mAdd = ft.GetMethod("Add");
                        if (mAdd != null)
                        {
                            mAdd.Invoke(list, new[] { item });
                            fImg.SetValue(tempData, list);
                        }
                    }
                }
            }

            FieldInfo fLen = t.GetField("MovieLenth", All);
            if (fLen != null && fLen.FieldType == typeof(int))
                fLen.SetValue(tempData, 1);
        }

        private static bool GetOrLoadCustomAssets(string code, out object sprite, out object tex)
        {
            sprite = null;
            tex = null;
            string path = "";
            lock (_cfgLock)
            {
                if (_customPaths != null && _customPaths.ContainsKey(code))
                    path = _customPaths[code];
            }
            if (string.IsNullOrEmpty(path) || !File.Exists(path))
                path = Path.Combine(CustomDir, code + ".png");
            if (!File.Exists(path)) return false;

            DateTime mt = File.GetLastWriteTimeUtc(path);
            lock (_cfgLock)
            {
                CachedAsset cached;
                if (_assetCache.TryGetValue(code, out cached) &&
                    string.Equals(cached.Path, path, StringComparison.OrdinalIgnoreCase) &&
                    cached.Mtime == mt &&
                    cached.Texture != null)
                {
                    sprite = cached.Sprite;
                    tex = cached.Texture;
                    return true;
                }
                try
                {
                    byte[] bytes = File.ReadAllBytes(path);
                    Type tTex = FindType("UnityEngine.Texture2D");
                    Type tConv = FindType("UnityEngine.ImageConversion");
                    Type tSprite = FindType("UnityEngine.Sprite");
                    Type tRect = FindType("UnityEngine.Rect");
                    Type tVec2 = FindType("UnityEngine.Vector2");
                    if (tTex == null || tConv == null) return false;

                    MethodInfo mLoad = tConv.GetMethod("LoadImage", new[] { tTex, typeof(byte[]), typeof(bool) });
                    if (mLoad == null)
                        mLoad = tConv.GetMethod("LoadImage", new[] { tTex, typeof(byte[]) });
                    if (mLoad == null) return false;

                    object loadedTex = Activator.CreateInstance(tTex, new object[] { 2, 2 });
                    object[] args = mLoad.GetParameters().Length == 3
                        ? new object[] { loadedTex, bytes, false }
                        : new object[] { loadedTex, bytes };
                    if (!(bool)mLoad.Invoke(null, args)) return false;

                    int w = (int)tTex.GetProperty("width", All).GetValue(loadedTex, null);
                    int h = (int)tTex.GetProperty("height", All).GetValue(loadedTex, null);
                    object createdSprite = null;
                    if (tSprite != null && tRect != null && tVec2 != null)
                    {
                        MethodInfo mCreate = tSprite.GetMethod("Create", new[] { tTex, tRect, tVec2, typeof(float) });
                        if (mCreate != null)
                        {
                            object rect = Activator.CreateInstance(tRect, new object[] { 0f, 0f, (float)w, (float)h });
                            object pivot = Activator.CreateInstance(tVec2, new object[] { 0.5f, 0.5f });
                            createdSprite = mCreate.Invoke(null, new object[] { loadedTex, rect, pivot, 100f });
                        }
                    }

                    _assetCache[code] = new CachedAsset
                    {
                        Sprite = createdSprite,
                        Texture = loadedTex,
                        Path = path,
                        Mtime = mt,
                    };
                    sprite = createdSprite;
                    tex = loadedTex;
                    Loader.Log("[killicon] 已加载自定义击杀图标 [" + code + "]: " + path + " (" + w + "x" + h + ")");
                    return true;
                }
                catch (Exception ex)
                {
                    Loader.Log("[killicon] 加载自定义图片失败 [" + code + "]: " + ex.Message);
                    return false;
                }
            }
        }

        private static void RefreshConfigIfDue()
        {
            int now = Environment.TickCount;
            if (unchecked(now - _lastCheckTick) >= 0 && unchecked(now - _lastCheckTick) < 250)
                return;
            if (RefreshConfigCore(now, false))
                SyncGameBootConfig(false);
        }

        private static bool RefreshConfigCore(int nowTick, bool forceCheck)
        {
            lock (_cfgLock)
            {
                if (!forceCheck && unchecked(nowTick - _lastCheckTick) >= 0 && unchecked(nowTick - _lastCheckTick) < 250)
                    return false;
                _lastCheckTick = nowTick;
                try
                {
                    if (!File.Exists(ConfigPath))
                    {
                        bool wasOn = _enabled;
                        _enabled = false;
                        _normal = "";
                        _headshot = "";
                        _knife = "";
                        _special = "";
                        _cfgMtime = DateTime.MinValue;
                        return wasOn;
                    }
                    DateTime mt = File.GetLastWriteTimeUtc(ConfigPath);
                    if (_cfgLoadedOnce && mt == _cfgMtime) return false;
                    _cfgLoadedOnce = true;
                    _cfgMtime = mt;

                    string raw = File.ReadAllText(ConfigPath);
                    _enabled = ReadBool(raw, "enabled", false);
                    _normal = ReadString(raw, "normal");
                    _headshot = ReadString(raw, "headshot");
                    _knife = ReadString(raw, "knife");
                    _special = ReadString(raw, "special");

                    Dictionary<string, string> paths = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                    Match mDict = Regex.Match(raw, "\"custom_paths\"\\s*:\\s*\\{([^}]*)\\}", RegexOptions.Singleline);
                    if (mDict.Success)
                    {
                        foreach (Match kv in Regex.Matches(mDict.Groups[1].Value, "\"(custom_[^\"]+)\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\""))
                        {
                            paths[kv.Groups[1].Value] = kv.Groups[2].Value.Replace("\\\"", "\"").Replace("\\\\", "\\");
                        }
                    }
                    _customPaths = paths;
                    Loader.Log("[killicon] 热加载配置: enabled=" + _enabled +
                               " N=" + _normal + " H=" + _headshot +
                               " K=" + _knife + " S=" + _special +
                               " custom=" + _customPaths.Count);
                    return true;
                }
                catch { return false; }
            }
        }

        private static bool ReadBool(string json, string key, bool fallback)
        {
            Match m = Regex.Match(json, "\"" + key + "\"\\s*:\\s*(true|false)", RegexOptions.IgnoreCase);
            return m.Success ? m.Groups[1].Value.Equals("true", StringComparison.OrdinalIgnoreCase) : fallback;
        }

        private static string ReadString(string json, string key)
        {
            Match m = Regex.Match(json, "\"" + key + "\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\"");
            if (!m.Success) return "";
            return m.Groups[1].Value.Replace("\\\"", "\"").Replace("\\\\", "\\");
        }

        public static int Restore()
        {
            int n = 0;
            lock (_hookLock)
            {
                _restored = true;
                foreach (FactoryHookEntry entry in _factoryHooks)
                {
                    if (entry != null && entry.Src != IntPtr.Zero && entry.Orig != null && WriteBytes(entry.Src, entry.Orig))
                        n++;
                }
                _factoryHooks.Clear();
                foreach (var kv in _bootHooks)
                {
                    if (kv.Key != IntPtr.Zero && kv.Value != null && WriteBytes(kv.Key, kv.Value))
                        n++;
                }
                _bootHooks.Clear();
                _bootApplied = false;
                _gameBootReady = false;
                _gameBootGetterHooked = false;
                _hookInstalled = false;
            }
            if (_origGameBootCaptured)
                SyncGameBootConfig(true);
            if (n > 0) Loader.Log("[killicon] 已还原 " + n + " 个击杀图标 Hook");
            return n;
        }

        private static bool WriteBytes(IntPtr addr, byte[] bytes)
        {
            if (addr == IntPtr.Zero || bytes == null || bytes.Length == 0) return false;
            try
            {
                uint oldProt;
                if (!VirtualProtect(addr, (UIntPtr)16, PAGE_EXECUTE_READWRITE, out oldProt))
                    return false;
                Marshal.Copy(bytes, 0, addr, bytes.Length);
                uint dummy;
                VirtualProtect(addr, (UIntPtr)16, oldProt, out dummy);
                return true;
            }
            catch { return false; }
        }
    }
}
