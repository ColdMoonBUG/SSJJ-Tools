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
    /// 纯客户端本地自定义喷漆替换（零上行网络包）。
    /// Hook SparyTextures.OnEnable / Awake，将本地喷漆贴图替换为 custom_spray.png。
    /// 支持 mtime 热加载（改图无需重开游戏）及 self_only / hide_name 选项。
    /// </summary>
    internal static class SprayMod
    {
        private const uint PAGE_EXECUTE_READWRITE = 0x40;
        private static readonly BindingFlags All = BindingFlags.Public | BindingFlags.NonPublic |
                                                   BindingFlags.Instance | BindingFlags.Static;
        private static readonly string ConfigPath = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "ssjj-toolbox", "custom_spray.json");

        private static readonly object _cfgLock = new object();
        private static readonly object _hookLock = new object();
        private static readonly List<Delegate> _pinned = new List<Delegate>();

        private static bool _started;
        private static volatile bool _restored;
        private static volatile bool _installed;
        private static int _lastCheckTick;

        private static DateTime _cfgMtime = DateTime.MinValue;
        private static DateTime _imgMtime = DateTime.MinValue;
        private static volatile bool _enabled;
        private static volatile bool _selfOnly = true;
        private static volatile bool _hideName;
        private static volatile string _imagePath = "";
        private static object _cachedTexture;
        private static string _cachedTexturePath = "";
        private static DateTime _cachedTextureMtime = DateTime.MinValue;

        // Hook: SparyTextures.OnEnable()
        private static IntPtr _srcPtr = IntPtr.Zero;
        private static byte[] _origBytes;
        private static byte[] _jmpBytes;
        private static Action<object> _invokeOriginal;

        // 反射缓存
        private static FieldInfo _fTexture;
        private static FieldInfo _fName;
        private static FieldInfo _fHasName;
        private static FieldInfo _fMaterial;
        private static FieldInfo _fMeshRenderer;
        private static bool _membersResolved;
        private static MethodInfo _mGetPlayerName;
        private static bool _playerNameResolved;

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool VirtualProtect(IntPtr address, UIntPtr size, uint newProtect, out uint oldProtect);

        public static void Start()
        {
            if (_started || IntPtr.Size != 8) return;
            _started = true;
            try
            {
                RefreshConfigCore(Environment.TickCount);
                Thread t = new Thread(InstallWhenReady);
                t.IsBackground = true;
                t.Name = "SsjjSprayInit";
                t.Start();
            }
            catch (Exception ex)
            {
                Loader.Log("[spray] 启动失败: " + ex.Message);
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
                    if (i == 0) Loader.Log("[spray] 安装重试中: " + ex.Message);
                }
                Thread.Sleep(500);
            }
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

        private static bool TryInstall()
        {
            lock (_hookLock)
            {
                if (_installed || _restored) return true;
                Type tSpray = FindType("SparyTextures");
                if (tSpray == null) return false;

                MethodInfo mTarget = tSpray.GetMethod("OnEnable", All, null, Type.EmptyTypes, null);
                if (mTarget == null)
                    mTarget = tSpray.GetMethod("Awake", All, null, Type.EmptyTypes, null);
                if (mTarget == null) return false;

                ResolveMembers(tSpray);
                RuntimeHelpers.PrepareMethod(mTarget.MethodHandle);
                IntPtr src = mTarget.MethodHandle.GetFunctionPointer();
                if (src == IntPtr.Zero) return false;

                byte[] orig = new byte[12];
                Marshal.Copy(src, orig, 0, 12);

                _invokeOriginal = BuildOriginalCaller(tSpray, mTarget);
                IntPtr dst = BuildHookEntry(tSpray);
                if (dst == IntPtr.Zero) return false;

                byte[] jmp = new byte[12];
                jmp[0] = 0x48;
                jmp[1] = 0xB8;
                byte[] addr = BitConverter.GetBytes(dst.ToInt64());
                Buffer.BlockCopy(addr, 0, jmp, 2, 8);
                jmp[10] = 0xFF;
                jmp[11] = 0xE0;

                if (!WriteBytes(src, jmp)) return false;

                _srcPtr = src;
                _origBytes = orig;
                _jmpBytes = jmp;
                _installed = true;
                Loader.Log("[spray] 已挂接 SparyTextures." + mTarget.Name + "（enabled=" + _enabled + "）");
                return true;
            }
        }

        private static void ResolveMembers(Type t)
        {
            if (_membersResolved) return;
            _membersResolved = true;
            _fTexture = t.GetField("Texture", All);
            _fName = t.GetField("Name", All);
            _fHasName = t.GetField("HasName", All);
            _fMaterial = t.GetField("material", All);
            _fMeshRenderer = t.GetField("meshRenderer", All);
        }

        private static Action<object> BuildOriginalCaller(Type ownerType, MethodInfo target)
        {
            DynamicMethod dm = new DynamicMethod(
                "SsjjSprayOrigCall", typeof(void), new[] { typeof(object) },
                typeof(SprayMod).Module, true);
            ILGenerator il = dm.GetILGenerator();
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Castclass, ownerType);
            il.Emit(OpCodes.Call, target);
            il.Emit(OpCodes.Ret);
            Action<object> d = (Action<object>)dm.CreateDelegate(typeof(Action<object>));
            _pinned.Add(d);
            return d;
        }

        private static IntPtr BuildHookEntry(Type ownerType)
        {
            MethodInfo mOn = typeof(SprayMod).GetMethod("OnSprayHook", All);
            if (mOn == null) return IntPtr.Zero;
            DynamicMethod dm = new DynamicMethod(
                "SsjjSprayHookEntry", typeof(void), new[] { ownerType },
                typeof(SprayMod).Module, true);
            ILGenerator il = dm.GetILGenerator();
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Call, mOn);
            il.Emit(OpCodes.Ret);
            Type delType = typeof(Action<>).MakeGenericType(ownerType);
            Delegate d = dm.CreateDelegate(delType);
            _pinned.Add(d);
            RuntimeHelpers.PrepareMethod(d.Method.MethodHandle);
            return d.Method.MethodHandle.GetFunctionPointer();
        }

        public static void OnSprayHook(object instance)
        {
            try
            {
                ApplyToInstance(instance);
            }
            catch (Exception ex)
            {
                Loader.Log("[spray] 替换喷漆贴图异常: " + ex.Message);
            }

            lock (_hookLock)
            {
                if (_srcPtr == IntPtr.Zero || _origBytes == null || _invokeOriginal == null)
                    return;
                WriteBytes(_srcPtr, _origBytes);
                try
                {
                    _invokeOriginal(instance);
                }
                finally
                {
                    if (!_restored && _installed && _jmpBytes != null)
                        WriteBytes(_srcPtr, _jmpBytes);
                }
            }

            // 原 OnEnable/Awake 执行后再补一次材质贴图，确保不会因原方法重设材质被覆盖
            try
            {
                ApplyMaterialIfPresent(instance);
            }
            catch { }
        }

        private static void ApplyToInstance(object instance)
        {
            if (instance == null || _restored) return;
            RefreshConfigIfDue();
            if (!_enabled) return;

            ResolveMembers(instance.GetType());
            if (_selfOnly && !IsLocalSpray(instance)) return;

            object tex = GetOrLoadTexture();
            if (tex == null) return;

            if (_fTexture != null)
                _fTexture.SetValue(instance, tex);
            if (_hideName && _fHasName != null)
                _fHasName.SetValue(instance, 0);
        }

        private static void ApplyMaterialIfPresent(object instance)
        {
            if (instance == null || _restored || !_enabled) return;
            if (_selfOnly && !IsLocalSpray(instance)) return;
            object tex = _cachedTexture;
            if (tex == null) return;

            object mat = _fMaterial != null ? _fMaterial.GetValue(instance) : null;
            if (mat != null)
            {
                PropertyInfo pMainTex = mat.GetType().GetProperty("mainTexture", All);
                if (pMainTex != null && pMainTex.CanWrite)
                    pMainTex.SetValue(mat, tex, null);
            }
            if (_fMeshRenderer != null)
            {
                object mr = _fMeshRenderer.GetValue(instance);
                if (mr != null)
                {
                    PropertyInfo pMat = mr.GetType().GetProperty("material", All);
                    if (pMat != null)
                    {
                        object rmat = pMat.GetValue(mr, null);
                        if (rmat != null)
                        {
                            PropertyInfo pMainTex = rmat.GetType().GetProperty("mainTexture", All);
                            if (pMainTex != null && pMainTex.CanWrite)
                                pMainTex.SetValue(rmat, tex, null);
                        }
                    }
                }
            }
        }

        private static bool IsLocalSpray(object instance)
        {
            if (_fName == null) return true;
            string sprayName = (_fName.GetValue(instance) as string) ?? "";
            if (string.IsNullOrEmpty(sprayName)) return true;

            string localName = GetLocalPlayerName();
            if (string.IsNullOrEmpty(localName)) return true;

            if (string.Equals(sprayName, localName, StringComparison.OrdinalIgnoreCase))
                return true;
            // 直播模式下假名也可能是喷漆名来源
            string display = StreamerMode.ResolveDisplayName(localName);
            if (!string.IsNullOrEmpty(display) &&
                string.Equals(sprayName, display, StringComparison.OrdinalIgnoreCase))
                return true;
            return false;
        }

        private static string GetLocalPlayerName()
        {
            try
            {
                if (!_playerNameResolved)
                {
                    _playerNameResolved = true;
                    Type uiCond = FindType("Assets.Sources.Modules.Ui.UiEventCondition.UiIEventCondition");
                    if (uiCond != null)
                        _mGetPlayerName = uiCond.GetMethod("Get_uiMyPlayer_PlayerName", All, null, Type.EmptyTypes, null);
                }
                if (_mGetPlayerName != null)
                    return (_mGetPlayerName.Invoke(null, null) as string) ?? "";
            }
            catch { }
            return "";
        }

        private static object GetOrLoadTexture()
        {
            string path = _imagePath;
            if (string.IsNullOrEmpty(path) || !File.Exists(path)) return null;
            DateTime mt = File.GetLastWriteTimeUtc(path);
            lock (_cfgLock)
            {
                if (_cachedTexture != null &&
                    string.Equals(_cachedTexturePath, path, StringComparison.OrdinalIgnoreCase) &&
                    _cachedTextureMtime == mt)
                {
                    return _cachedTexture;
                }
                try
                {
                    byte[] bytes = File.ReadAllBytes(path);
                    Type tTex = FindType("UnityEngine.Texture2D");
                    Type tConv = FindType("UnityEngine.ImageConversion");
                    if (tTex == null || tConv == null) return null;

                    MethodInfo mLoad = tConv.GetMethod("LoadImage", new[] { tTex, typeof(byte[]), typeof(bool) });
                    if (mLoad == null)
                        mLoad = tConv.GetMethod("LoadImage", new[] { tTex, typeof(byte[]) });
                    if (mLoad == null) return null;

                    object tex = Activator.CreateInstance(tTex, new object[] { 2, 2 });
                    object[] args = mLoad.GetParameters().Length == 3
                        ? new object[] { tex, bytes, false }
                        : new object[] { tex, bytes };
                    bool ok = (bool)mLoad.Invoke(null, args);
                    if (!ok) return null;

                    // 设置 Clamp 防止墙面边缘拉伸
                    PropertyInfo pWrap = tTex.GetProperty("wrapMode", All);
                    if (pWrap != null && pWrap.CanWrite)
                    {
                        try { pWrap.SetValue(tex, Enum.ToObject(pWrap.PropertyType, 1), null); } // Clamp = 1
                        catch { }
                    }
                    PropertyInfo pName = tTex.GetProperty("name", All);
                    if (pName != null && pName.CanWrite)
                    {
                        try { pName.SetValue(tex, "CustomSprayTex", null); } catch { }
                    }

                    _cachedTexture = tex;
                    _cachedTexturePath = path;
                    _cachedTextureMtime = mt;
                    Loader.Log("[spray] 已加载自定义喷漆贴图: " + path + " (" + bytes.Length + " B)");
                    return tex;
                }
                catch (Exception ex)
                {
                    Loader.Log("[spray] 加载贴图失败: " + ex.Message);
                    return null;
                }
            }
        }

        private static void RefreshConfigIfDue()
        {
            int now = Environment.TickCount;
            if (unchecked(now - _lastCheckTick) >= 0 && unchecked(now - _lastCheckTick) < 500)
                return;
            RefreshConfigCore(now);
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
                        _enabled = false;
                        return;
                    }
                    DateTime mt = File.GetLastWriteTimeUtc(ConfigPath);
                    if (mt == _cfgMtime) return;
                    _cfgMtime = mt;

                    string raw = File.ReadAllText(ConfigPath);
                    _enabled = ReadBool(raw, "enabled", false);
                    _selfOnly = ReadBool(raw, "self_only", true);
                    _hideName = ReadBool(raw, "hide_name", false);
                    _imagePath = ReadString(raw, "image_path");

                    if (!string.IsNullOrEmpty(_imagePath) && File.Exists(_imagePath))
                    {
                        DateTime imt = File.GetLastWriteTimeUtc(_imagePath);
                        if (imt != _imgMtime)
                        {
                            _imgMtime = imt;
                            _cachedTexture = null;
                        }
                    }
                    Loader.Log("[spray] 热加载配置: enabled=" + _enabled +
                               " self_only=" + _selfOnly + " hide_name=" + _hideName);
                }
                catch { }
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
            lock (_hookLock)
            {
                _restored = true;
                if (!_installed || _srcPtr == IntPtr.Zero || _origBytes == null)
                    return 0;
                bool ok = WriteBytes(_srcPtr, _origBytes);
                _installed = false;
                _srcPtr = IntPtr.Zero;
                _origBytes = null;
                _jmpBytes = null;
                if (ok)
                {
                    Loader.Log("[spray] 已还原 SparyTextures Hook");
                    return 1;
                }
                return 0;
            }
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
