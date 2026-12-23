using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Reflection.Emit;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace System.Configuration.Internal
{
    /// <summary>
    /// 本地角色解锁与角色建模/手模替换（零闪烁 IL Getter Hook 架构，参照 WeaponSwapper / BootConfigData 模式）。
    ///
    /// 原理：
    ///   不修改 PlayerEntityData 底层字段（避免与服务端快照每帧打架导致模型反复重建/闪烁），
    ///   而是直接挂接 NetData.PlayerEntityData 的 3 个只读 Getter：
    ///     - get_Career()           第三人称角色身体建模
    ///     - get_CareerSkin()       替换时清空旧皮肤避免覆盖新角色
    ///     - get_CurrentHandName()  第一人称手模（可独立开关，默认开启）
    ///   严格按 target_mode (self / enemy / ally / others / all) 与本机 ID/阵营过滤，退出 100% 还原。
    /// </summary>
    internal static class RoleMod
    {
        private const uint PAGE_EXECUTE_READWRITE = 0x40;
        private static readonly BindingFlags All =
            BindingFlags.Public | BindingFlags.NonPublic |
            BindingFlags.Instance | BindingFlags.Static;

        private static readonly string ConfigPath = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "ssjj-toolbox", "role_mod.json");

        private static readonly object _cfgLock = new object();
        private static readonly object _hookLock = new object();
        private static readonly List<Delegate> _pinned = new List<Delegate>();
        private static readonly List<KeyValuePair<IntPtr, byte[]>> _hooks =
            new List<KeyValuePair<IntPtr, byte[]>>();

        private static bool _started;
        private static volatile bool _installed;
        private static volatile bool _restored;
        private static int _lastCheckTick;
        private static DateTime _lastMtime = DateTime.MinValue;
        private static bool _fileExisted;

        private static volatile bool _enabled;
        private static volatile bool _replaceHand = true;
        private static volatile int _roleId;
        private static volatile int _charId;
        private static volatile string _roleName = "";
        private static volatile string _carrer = "";
        private static volatile string _targetMode = "self";
        private static volatile string _customPath = "";

        // 一次性缓存的 PlayerEntityData 底层字段（读原值绝不递归调用 getter）
        private static FieldInfo _fId;
        private static FieldInfo _fTeam;
        private static FieldInfo _fCareer;
        private static FieldInfo _fCareerSkin;
        private static FieldInfo _fCurrentHandName;

        private static volatile int _localTeam = -1;
        private static bool _careerHitLogged;
        private static bool _handHitLogged;
        private static bool _handMissLogged;
        private static bool _careerMissLogged;

        // 从 SSJJAsset.AssetBundle.AssetBundleManager.AssetBundleManifest 一次性索引真实存在的 player/* 与 viewhand/* 资源包
        // 避免返回不存在的 viewhand/<carrer> 导致 Unity 加载失败、第一人称手模与枪模一并消失
        private static readonly object _manifestLock = new object();
        private static volatile bool _manifestIndexed;
        private static HashSet<string> _validViewHands;
        private static HashSet<string> _validPlayers;

        // 第三方 AssetBundle 缓存
        private static object _customBundle;
        private static string _customBundlePath = "";
        private static DateTime _customBundleMtime = DateTime.MinValue;
        private static bool _customBundleWarned;

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool VirtualProtect(IntPtr addr, UIntPtr size, uint newProt, out uint oldProt);

        public static void Start()
        {
            if (_started || IntPtr.Size != 8) return;
            _started = true;
            _restored = false;
            try
            {
                RefreshConfigForce();
                Thread t = new Thread(InstallWhenReady);
                t.IsBackground = true;
                t.Name = "SsjjRoleModInit";
                t.Start();
            }
            catch (Exception ex)
            {
                Loader.Log("[role] 启动失败: " + ex.Message);
            }
        }

        private static void InstallWhenReady()
        {
            for (int i = 0; i < 240 && !_restored && !_installed; i++)
            {
                try
                {
                    if (TryInstall()) return;
                }
                catch (Exception ex)
                {
                    if (i == 0) Loader.Log("[role] 安装重试中: " + ex.Message);
                }
                Thread.Sleep(250);
            }
        }

        private static bool TryInstall()
        {
            lock (_hookLock)
            {
                if (_installed || _restored) return true;
                Type pdType = FindType("NetData.PlayerEntityData");
                if (pdType == null) return false;

                _fId = pdType.GetField("_id", All);
                _fTeam = pdType.GetField("_team", All) ?? pdType.GetField("_teamId", All);
                _fCareer = pdType.GetField("_career", All);
                _fCareerSkin = pdType.GetField("_careerSkin", All);
                _fCurrentHandName = pdType.GetField("_currentHandName", All);

                int ok = 0;
                if (InstallStringGetterHook(pdType, "get_Career", nameof(ResolveCareer))) ok++;
                if (InstallStringGetterHook(pdType, "get_CareerSkin", nameof(ResolveCareerSkin))) ok++;
                if (InstallStringGetterHook(pdType, "get_CurrentHandName", nameof(ResolveHandName))) ok++;

                if (ok > 0)
                {
                    _installed = true;
                    Loader.Log("[role] 已安装 PlayerEntityData 零闪烁 IL Hook (" + ok + "/3: Career/CareerSkin/CurrentHandName)");
                    return true;
                }
                return false;
            }
        }

        private static bool InstallStringGetterHook(Type targetType, string methodName, string helperName)
        {
            MethodInfo m = targetType.GetMethod(methodName, BindingFlags.Public | BindingFlags.Instance, null, Type.EmptyTypes, null);
            if (m == null || m.ReturnType != typeof(string)) return false;
            MethodInfo helper = typeof(RoleMod).GetMethod(helperName, BindingFlags.Public | BindingFlags.Static);
            if (helper == null) return false;

            DynamicMethod dm = new DynamicMethod("SsjjRole_" + helperName, typeof(string), new[] { targetType }, typeof(RoleMod).Module, true);
            ILGenerator il = dm.GetILGenerator();
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Call, helper);
            il.Emit(OpCodes.Ret);
            Delegate del = dm.CreateDelegate(typeof(Func<,>).MakeGenericType(targetType, typeof(string)));
            _pinned.Add(del);
            RuntimeHelpers.PrepareMethod(del.Method.MethodHandle);
            IntPtr dst = del.Method.MethodHandle.GetFunctionPointer();

            RuntimeHelpers.PrepareMethod(m.MethodHandle);
            IntPtr src = m.MethodHandle.GetFunctionPointer();
            if (src == IntPtr.Zero || dst == IntPtr.Zero) return false;

            byte[] orig = new byte[12];
            Marshal.Copy(src, orig, 0, 12);
            byte[] jmp = new byte[12];
            jmp[0] = 0x48; jmp[1] = 0xB8;
            Buffer.BlockCopy(BitConverter.GetBytes(dst.ToInt64()), 0, jmp, 2, 8);
            jmp[10] = 0xFF; jmp[11] = 0xE0;
            if (!WriteBytes(src, jmp)) return false;

            _hooks.Add(new KeyValuePair<IntPtr, byte[]>(src, orig));
            return true;
        }

        private static int ReadNullableInt(object val)
        {
            if (val == null) return -1;
            if (val is int) return (int)val;
            try { return Convert.ToInt32(val); }
            catch { return -1; }
        }

        private static bool ShouldApplyTo(object pd, out bool isMyPlayer)
        {
            isMyPlayer = false;
            if (pd == null || _restored) return false;
            RefreshConfigIfDue();

            int ownerId = _fId != null ? ReadNullableInt(_fId.GetValue(pd)) : -1;
            int localId = WeaponSwapper.GetLocalPlayerId();
            int entTeam = _fTeam != null ? ReadNullableInt(_fTeam.GetValue(pd)) : -1;

            if (localId > 0 && ownerId == localId)
            {
                isMyPlayer = true;
                if (entTeam >= 0) _localTeam = entTeam;
            }

            if (!_enabled) return false;
            if (!string.IsNullOrEmpty(_customPath))
                EnsureCustomBundleLoaded(_customPath);
            if (string.IsNullOrEmpty(_carrer) || _carrer.StartsWith("custom_role_", StringComparison.OrdinalIgnoreCase))
                return false;

            string mode = _targetMode ?? "self";
            if (mode == "all") return true;
            if (mode == "self") return isMyPlayer;
            if (mode == "others") return localId > 0 && ownerId > 0 && !isMyPlayer;
            if (mode == "enemy") return !isMyPlayer && _localTeam >= 0 && entTeam >= 0 && entTeam != _localTeam;
            if (mode == "ally") return !isMyPlayer && _localTeam >= 0 && entTeam >= 0 && entTeam == _localTeam;
            return false;
        }

        private static bool EnsureManifestIndex()
        {
            if (_manifestIndexed) return true;
            lock (_manifestLock)
            {
                if (_manifestIndexed) return true;
                try
                {
                    Type tMgr = FindType("SSJJAsset.AssetBundle.AssetBundleManager");
                    if (tMgr == null) return false;
                    FieldInfo fMan = tMgr.GetField("AssetBundleManifest", All);
                    if (fMan == null) return false;
                    object manifest = fMan.GetValue(null);
                    if (manifest == null) return false;

                    FieldInfo fList = manifest.GetType().GetField("_fileList", All);
                    if (fList == null) return false;
                    System.Collections.IDictionary dict = fList.GetValue(manifest) as System.Collections.IDictionary;
                    if (dict == null || dict.Count == 0) return false;

                    HashSet<string> hands = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    HashSet<string> players = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    foreach (object key in dict.Keys)
                    {
                        if (key == null) continue;
                        string s = key.ToString();
                        if (string.IsNullOrEmpty(s) || s.IndexOf('$') >= 0) continue;
                        if (s.StartsWith("viewhand/", StringComparison.OrdinalIgnoreCase))
                        {
                            string name = s.Substring(9);
                            if (name.Length > 0 && name.IndexOf('/') < 0) hands.Add(name);
                        }
                        else if (s.StartsWith("player/", StringComparison.OrdinalIgnoreCase))
                        {
                            string name = s.Substring(7);
                            if (name.Length > 0 && name.IndexOf('/') < 0) players.Add(name);
                        }
                    }
                    if (hands.Count == 0 && players.Count == 0) return false;

                    _validViewHands = hands;
                    _validPlayers = players;
                    _manifestIndexed = true;
                    Loader.Log("[role] 已索引资源清单: player=" + players.Count + " 款, viewhand=" + hands.Count + " 款");
                    return true;
                }
                catch { return false; }
            }
        }

        private static string ResolveValidHand(string carrer, string orig)
        {
            if (string.IsNullOrEmpty(carrer)) return orig;
            // 必须先确认 AssetBundleManifest 已就绪且目标 viewhand 包真实存在，绝不返回无效包名导致丢手丢枪
            if (!EnsureManifestIndex() || _validViewHands == null || _validViewHands.Count == 0)
                return orig;

            if (_validViewHands.Contains(carrer))
                return carrer;

            // 尝试剥离 _ct / _t 后缀或按原手模阵营后缀回退匹配（部分角色共用基础手模）
            string baseName = carrer;
            if (baseName.EndsWith("_ct", StringComparison.OrdinalIgnoreCase))
                baseName = baseName.Substring(0, baseName.Length - 3);
            else if (baseName.EndsWith("_t", StringComparison.OrdinalIgnoreCase))
                baseName = baseName.Substring(0, baseName.Length - 2);

            if (baseName.Length > 0)
            {
                if (_validViewHands.Contains(baseName)) return baseName;
                bool origIsCt = orig != null && orig.EndsWith("_ct", StringComparison.OrdinalIgnoreCase);
                string first = baseName + (origIsCt ? "_ct" : "_t");
                string second = baseName + (origIsCt ? "_t" : "_ct");
                if (_validViewHands.Contains(first)) return first;
                if (_validViewHands.Contains(second)) return second;
            }

            if (!_handMissLogged)
            {
                _handMissLogged = true;
                Loader.Log("[role] 角色 " + carrer + " 无对应 viewhand 资源包，自动保留原手模 " + orig + "（防止丢手丢枪）");
            }
            return orig;
        }

        public static string ResolveCareer(object pd)
        {
            string orig = "";
            try
            {
                if (pd != null && _fCareer != null) orig = (_fCareer.GetValue(pd) as string) ?? "";
                bool isMy;
                if (!ShouldApplyTo(pd, out isMy)) return orig;
                string target = _carrer;
                if (EnsureManifestIndex() && _validPlayers != null && _validPlayers.Count > 0 && !_validPlayers.Contains(target))
                {
                    if (!_careerMissLogged)
                    {
                        _careerMissLogged = true;
                        Loader.Log("[role] 目标 " + target + " 无对应 player 资源包，保留原角色 " + orig);
                    }
                    return orig;
                }
                if (!_careerHitLogged)
                {
                    _careerHitLogged = true;
                    Loader.Log("[role] Career 零闪烁命中 (mode=" + _targetMode + " self=" + isMy + "): " + orig + " -> " + target);
                }
                return target;
            }
            catch { return orig; }
        }

        public static string ResolveCareerSkin(object pd)
        {
            string orig = "";
            try
            {
                if (pd != null && _fCareerSkin != null) orig = (_fCareerSkin.GetValue(pd) as string) ?? "";
                bool isMy;
                if (!ShouldApplyTo(pd, out isMy)) return orig;
                return "";
            }
            catch { return orig; }
        }

        public static string ResolveHandName(object pd)
        {
            string orig = "";
            try
            {
                if (pd != null && _fCurrentHandName != null) orig = (_fCurrentHandName.GetValue(pd) as string) ?? "";
                if (!_replaceHand) return orig;
                bool isMy;
                if (!ShouldApplyTo(pd, out isMy)) return orig;
                string target = ResolveValidHand(_carrer, orig);
                if (!string.Equals(target, orig, StringComparison.OrdinalIgnoreCase) && !_handHitLogged)
                {
                    _handHitLogged = true;
                    Loader.Log("[role] CurrentHandName 零闪烁命中 (mode=" + _targetMode + " self=" + isMy + "): " + orig + " -> " + target);
                }
                return target;
            }
            catch { return orig; }
        }

        // 保留兼容空桩，防止旧调用点报错
        public static void ApplyToPlayerBasicInfo(object current, bool isMyPlayer) { }

        public static int Restore()
        {
            _restored = true;
            int n = 0;
            lock (_hookLock)
            {
                foreach (var kv in _hooks)
                {
                    if (kv.Key != IntPtr.Zero && kv.Value != null && WriteBytes(kv.Key, kv.Value))
                        n++;
                }
                _hooks.Clear();
                _installed = false;
            }
            UnloadCustomBundle();
            if (n > 0) Loader.Log("[role] 已还原 " + n + " 个角色替换 Hook");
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

        private static void EnsureCustomBundleLoaded(string path)
        {
            if (string.IsNullOrEmpty(path) || !File.Exists(path)) return;
            string ext = (Path.GetExtension(path) ?? "").ToLowerInvariant();
            if (ext != ".ab" && ext != ".unity3d" && ext != ".bundle")
            {
                if (!_customBundleWarned)
                {
                    _customBundleWarned = true;
                    Loader.Log("[role] 第三方模型 " + Path.GetFileName(path) + " 为原始格式(" + ext + ")，需打包为 .ab/.unity3d/.bundle");
                }
                return;
            }
            try
            {
                DateTime mt = File.GetLastWriteTimeUtc(path);
                if (_customBundle != null && string.Equals(_customBundlePath, path, StringComparison.OrdinalIgnoreCase) && mt == _customBundleMtime)
                    return;
                UnloadCustomBundle();
                Type abType = FindType("UnityEngine.AssetBundle");
                if (abType == null) return;
                MethodInfo mLoad = abType.GetMethod("LoadFromFile", BindingFlags.Public | BindingFlags.Static, null, new[] { typeof(string) }, null);
                if (mLoad == null) return;
                object bundle = mLoad.Invoke(null, new object[] { path });
                if (bundle == null) return;
                _customBundle = bundle;
                _customBundlePath = path;
                _customBundleMtime = mt;
                _customBundleWarned = false;
                Loader.Log("[role] 已加载第三方 AssetBundle: " + Path.GetFileName(path));
            }
            catch { }
        }

        private static void UnloadCustomBundle()
        {
            if (_customBundle == null) return;
            try
            {
                MethodInfo mUnload = _customBundle.GetType().GetMethod("Unload", new[] { typeof(bool) });
                if (mUnload != null) mUnload.Invoke(_customBundle, new object[] { false });
            }
            catch { }
            _customBundle = null;
            _customBundlePath = "";
            _customBundleMtime = DateTime.MinValue;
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

        private static void RefreshConfigIfDue()
        {
            int now = Environment.TickCount;
            int elapsed = unchecked(now - _lastCheckTick);
            if (elapsed >= 0 && elapsed < 500) return;
            RefreshConfigCore(now);
        }

        private static void RefreshConfigForce()
        {
            RefreshConfigCore(Environment.TickCount);
        }

        private static void RefreshConfigCore(int nowTick)
        {
            lock (_cfgLock)
            {
                _lastCheckTick = nowTick;
                try
                {
                    if (!File.Exists(ConfigPath))
                    {
                        if (_fileExisted)
                        {
                            _fileExisted = false;
                            _lastMtime = DateTime.MinValue;
                            _enabled = false;
                            _replaceHand = true;
                            _roleId = 0;
                            _charId = 0;
                            _roleName = "";
                            _carrer = "";
                            _targetMode = "self";
                            _customPath = "";
                        }
                        return;
                    }
                    DateTime mt = File.GetLastWriteTimeUtc(ConfigPath);
                    if (_fileExisted && mt == _lastMtime) return;
                    _fileExisted = true;
                    _lastMtime = mt;
                    string raw = File.ReadAllText(ConfigPath, Encoding.UTF8);
                    _enabled = ExtractBool(raw, "enabled", false);
                    _replaceHand = ExtractBool(raw, "replace_hand", true);
                    _roleId = ExtractInt(raw, "role_id", 0);
                    _charId = ExtractInt(raw, "char_id", _roleId);
                    _roleName = ExtractStr(raw, "role_name");
                    _carrer = ExtractStr(raw, "carrer");
                    string mode = (ExtractStr(raw, "target_mode") ?? "self").Trim().ToLowerInvariant();
                    _targetMode = (mode == "others" || mode == "enemy" || mode == "ally" || mode == "all") ? mode : "self";
                    _customPath = ExtractStr(raw, "custom_path");
                    _careerHitLogged = false;
                    _handHitLogged = false;
                    _handMissLogged = false;
                    _careerMissLogged = false;
                    _customBundleWarned = false;
                    Loader.Log("[role] 热加载配置: enabled=" + _enabled +
                               " replace_hand=" + _replaceHand +
                               " mode=" + _targetMode +
                               " carrer=" + _carrer);
                }
                catch { }
            }
        }

        private static bool ExtractBool(string json, string key, bool defVal)
        {
            Match m = Regex.Match(json, "\"" + Regex.Escape(key) + "\"\\s*:\\s*(true|false)", RegexOptions.IgnoreCase);
            return m.Success ? m.Groups[1].Value.Equals("true", StringComparison.OrdinalIgnoreCase) : defVal;
        }

        private static int ExtractInt(string json, string key, int defVal)
        {
            Match m = Regex.Match(json, "\"" + Regex.Escape(key) + "\"\\s*:\\s*(-?\\d+)");
            int v;
            return m.Success && int.TryParse(m.Groups[1].Value, out v) ? v : defVal;
        }

        private static string ExtractStr(string json, string key)
        {
            Match m = Regex.Match(json, "\"" + Regex.Escape(key) + "\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\"");
            if (!m.Success) return "";
            return m.Groups[1].Value.Replace("\\\\", "\\").Replace("\\\"", "\"");
        }
    }
}
