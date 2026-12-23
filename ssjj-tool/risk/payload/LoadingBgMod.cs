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
    /// 战斗端 Unity 加载背景图替换（Hook SSJJ.BattleLoading.BattleLoadingViewModel.Start）。
    /// 读取 %LOCALAPPDATA%\ssjj-toolbox\custom_bg.json 中 loading 槽位配置，
    /// 直接将 Back / RpgBack（RawImage 或 Image）替换为本地自定义图片（loading.png）。
    /// </summary>
    internal static class LoadingBgMod
    {
        private const uint PAGE_EXECUTE_READWRITE = 0x40;
        private static readonly BindingFlags All =
            BindingFlags.Public | BindingFlags.NonPublic |
            BindingFlags.Instance | BindingFlags.Static;

        private static readonly string ConfigPath = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "ssjj-toolbox", "custom_bg.json");
        private static readonly string DefaultImgPath = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "ssjj-toolbox", "custom_bg", "loading.png");

        private static readonly object _hookLock = new object();
        private static readonly List<Delegate> _pinned = new List<Delegate>();
        private static bool _started;
        private static volatile bool _restored;
        private static volatile bool _installed;
        private static volatile bool _enabled;
        private static volatile string _imgPath = "";

        private static IntPtr _srcPtr = IntPtr.Zero;
        private static byte[] _origBytes;
        private static byte[] _jmpBytes;
        private static Action<object> _invokeOrig;

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool VirtualProtect(IntPtr addr, UIntPtr size, uint newProt, out uint oldProt);

        public static void Start()
        {
            if (_started || IntPtr.Size != 8) return;
            _started = true;
            try
            {
                LoadConfig();
                if (!_enabled || string.IsNullOrEmpty(_imgPath) || !File.Exists(_imgPath))
                    return;
                Thread t = new Thread(InstallWhenReady);
                t.IsBackground = true;
                t.Name = "SsjjLoadingBgInit";
                t.Start();
            }
            catch (Exception ex)
            {
                Loader.Log("[bg] 启动战斗加载背景模块失败: " + ex.Message);
            }
        }

        private static void LoadConfig()
        {
            _enabled = false;
            _imgPath = "";
            if (!File.Exists(ConfigPath)) return;
            string raw = File.ReadAllText(ConfigPath);
            int idx = raw.IndexOf("\"loading\"", StringComparison.OrdinalIgnoreCase);
            if (idx < 0) return;
            string sub = raw.Substring(idx);
            int braceEnd = sub.IndexOf('}');
            if (braceEnd > 0) sub = sub.Substring(0, braceEnd + 1);
            Match mEn = Regex.Match(sub, "\"enabled\"\\s*:\\s*(true|false)", RegexOptions.IgnoreCase);
            if (!mEn.Success || !mEn.Groups[1].Value.Equals("true", StringComparison.OrdinalIgnoreCase))
                return;
            _enabled = true;
            Match mPath = Regex.Match(sub, "\"image_path\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\"");
            if (mPath.Success)
                _imgPath = mPath.Groups[1].Value.Replace("\\\\", "\\").Replace("\\\"", "\"");
            if (string.IsNullOrEmpty(_imgPath) && File.Exists(DefaultImgPath))
                _imgPath = DefaultImgPath;
        }

        private static void InstallWhenReady()
        {
            for (int i = 0; i < 200 && !_restored && !_installed; i++)
            {
                try
                {
                    if (TryInstall()) return;
                }
                catch { }
                Thread.Sleep(50);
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
                Type vmType = FindType("SSJJ.BattleLoading.BattleLoadingViewModel");
                if (vmType == null) return false;
                MethodInfo mStart = vmType.GetMethod("Start", All, null, Type.EmptyTypes, null);
                if (mStart == null || mStart.IsStatic || mStart.ReturnType != typeof(void)) return false;

                RuntimeHelpers.PrepareMethod(mStart.MethodHandle);
                IntPtr src = mStart.MethodHandle.GetFunctionPointer();
                if (src == IntPtr.Zero) return false;

                byte[] orig = new byte[12];
                Marshal.Copy(src, orig, 0, 12);

                // Original caller
                DynamicMethod dmOrig = new DynamicMethod("SsjjBgOrig", typeof(void), new[] { typeof(object) }, typeof(LoadingBgMod).Module, true);
                ILGenerator ilO = dmOrig.GetILGenerator();
                ilO.Emit(OpCodes.Ldarg_0);
                ilO.Emit(OpCodes.Castclass, vmType);
                ilO.Emit(OpCodes.Call, mStart);
                ilO.Emit(OpCodes.Ret);
                _invokeOrig = (Action<object>)dmOrig.CreateDelegate(typeof(Action<object>));
                _pinned.Add(_invokeOrig);

                // Hook entry
                MethodInfo mOn = typeof(LoadingBgMod).GetMethod("OnStart", All);
                DynamicMethod dmHook = new DynamicMethod("SsjjBgHook", typeof(void), new[] { vmType }, typeof(LoadingBgMod).Module, true);
                ILGenerator ilH = dmHook.GetILGenerator();
                ilH.Emit(OpCodes.Ldarg_0);
                ilH.Emit(OpCodes.Call, mOn);
                ilH.Emit(OpCodes.Ret);
                Delegate del = dmHook.CreateDelegate(typeof(Action<>).MakeGenericType(vmType));
                _pinned.Add(del);
                RuntimeHelpers.PrepareMethod(del.Method.MethodHandle);
                IntPtr dst = del.Method.MethodHandle.GetFunctionPointer();

                byte[] jmp = new byte[12];
                jmp[0] = 0x48; jmp[1] = 0xB8;
                Buffer.BlockCopy(BitConverter.GetBytes(dst.ToInt64()), 0, jmp, 2, 8);
                jmp[10] = 0xFF; jmp[11] = 0xE0;

                if (!WriteBytes(src, jmp)) return false;
                _srcPtr = src;
                _origBytes = orig;
                _jmpBytes = jmp;
                _installed = true;
                Loader.Log("[bg] 已挂接 BattleLoadingViewModel.Start (战斗加载背景图)");
                return true;
            }
        }

        public static void OnStart(object viewModel)
        {
            lock (_hookLock)
            {
                if (_srcPtr != IntPtr.Zero && _origBytes != null && _invokeOrig != null)
                {
                    WriteBytes(_srcPtr, _origBytes);
                    try { _invokeOrig(viewModel); }
                    finally
                    {
                        if (!_restored && _installed && _jmpBytes != null)
                            WriteBytes(_srcPtr, _jmpBytes);
                    }
                }
            }
            try
            {
                if (_enabled && !_restored && viewModel != null)
                    ApplyCustomBackground(viewModel);
            }
            catch (Exception ex)
            {
                Loader.Log("[bg] 替换战斗加载背景异常: " + ex.Message);
            }
        }

        private static object Member(object obj, string name)
        {
            if (obj == null) return null;
            Type t = obj.GetType();
            FieldInfo f = t.GetField(name, All);
            if (f != null) return f.GetValue(obj);
            PropertyInfo p = t.GetProperty(name, All);
            return p == null ? null : p.GetValue(obj, null);
        }

        private static object LoadTexture2D(string path, out int w, out int h)
        {
            w = 0; h = 0;
            if (!File.Exists(path)) return null;
            byte[] data = File.ReadAllBytes(path);
            Type texType = FindType("UnityEngine.Texture2D");
            if (texType == null) return null;
            object tex = Activator.CreateInstance(texType, new object[] { 2, 2 });
            Type imgConv = FindType("UnityEngine.ImageConversion");
            bool loaded = false;
            if (imgConv != null)
            {
                MethodInfo mLoad = imgConv.GetMethod("LoadImage", BindingFlags.Public | BindingFlags.Static,
                    null, new[] { texType, typeof(byte[]) }, null);
                if (mLoad != null) loaded = (bool)mLoad.Invoke(null, new object[] { tex, data });
            }
            if (!loaded)
            {
                MethodInfo mLoad = texType.GetMethod("LoadImage", BindingFlags.Public | BindingFlags.Instance,
                    null, new[] { typeof(byte[]) }, null);
                if (mLoad != null) loaded = (bool)mLoad.Invoke(tex, new object[] { data });
            }
            if (!loaded) return null;
            PropertyInfo pw = texType.GetProperty("width", All);
            PropertyInfo ph = texType.GetProperty("height", All);
            if (pw != null) w = Convert.ToInt32(pw.GetValue(tex, null));
            if (ph != null) h = Convert.ToInt32(ph.GetValue(tex, null));
            return tex;
        }

        private static object CreateSprite(object tex, int w, int h)
        {
            Type spType = FindType("UnityEngine.Sprite");
            Type rectType = FindType("UnityEngine.Rect");
            Type vec2Type = FindType("UnityEngine.Vector2");
            if (spType == null || rectType == null || vec2Type == null || w <= 0 || h <= 0) return null;
            object rect = Activator.CreateInstance(rectType, new object[] { 0f, 0f, (float)w, (float)h });
            object pivot = Activator.CreateInstance(vec2Type, new object[] { 0.5f, 0.5f });
            MethodInfo mCreate = spType.GetMethod("Create", BindingFlags.Public | BindingFlags.Static,
                null, new[] { tex.GetType(), rectType, vec2Type }, null);
            return mCreate == null ? null : mCreate.Invoke(null, new object[] { tex, rect, pivot });
        }

        private static void ApplyCustomBackground(object viewModel)
        {
            int w, h;
            object tex = LoadTexture2D(_imgPath, out w, out h);
            if (tex == null) return;
            object sprite = null;
            int replaced = 0;
            foreach (string name in new[] { "Back", "RpgBack" })
            {
                object comp = Member(viewModel, name);
                if (comp == null) continue;
                Type ct = comp.GetType();
                PropertyInfo pTex = ct.GetProperty("texture", All);
                if (pTex != null && pTex.CanWrite)
                {
                    pTex.SetValue(comp, tex, null);
                    replaced++;
                    continue;
                }
                PropertyInfo pSp = ct.GetProperty("sprite", All);
                if (pSp != null && pSp.CanWrite)
                {
                    if (sprite == null) sprite = CreateSprite(tex, w, h);
                    if (sprite != null)
                    {
                        pSp.SetValue(comp, sprite, null);
                        replaced++;
                    }
                }
            }
            Loader.Log("[bg] 已替换战斗加载背景图 (" + replaced + " 处, " + w + "x" + h + "): " + Path.GetFileName(_imgPath));
        }

        private static bool WriteBytes(IntPtr addr, byte[] bytes)
        {
            uint oldProt;
            if (!VirtualProtect(addr, (UIntPtr)bytes.Length, PAGE_EXECUTE_READWRITE, out oldProt))
                return false;
            try { Marshal.Copy(bytes, 0, addr, bytes.Length); return true; }
            finally { uint _; VirtualProtect(addr, (UIntPtr)bytes.Length, oldProt, out _); }
        }

        public static int Restore()
        {
            _restored = true;
            lock (_hookLock)
            {
                if (_installed && _srcPtr != IntPtr.Zero && _origBytes != null)
                {
                    _installed = false;
                    if (WriteBytes(_srcPtr, _origBytes)) return 1;
                }
            }
            return 0;
        }
    }
}
