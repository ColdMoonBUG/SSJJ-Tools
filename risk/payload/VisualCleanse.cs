using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Reflection.Emit;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;

namespace SsjjRisk
{
    // Hide only local visual components. The bomb site's entity and planting logic remain intact.
    internal static class VisualCleanse
    {
        private const int BombSite = 0;
        private const int TeammateName = 1;
        private const int LoadingBackground = 2;
        private const uint PageExecuteReadWrite = 0x40;
        private static readonly BindingFlags All = BindingFlags.Public | BindingFlags.NonPublic |
                                                   BindingFlags.Instance | BindingFlags.Static;
        private static readonly string ConfigPath = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "ssjj-toolbox", "visual_cleanse.json");
        private static readonly HookState[] Hooks = new HookState[3];
        private static readonly object InstallLock = new object();
        private static readonly List<Delegate> Pinned = new List<Delegate>();
        private static readonly bool[] Enabled = new bool[3];
        private static volatile bool _restored;
        private static bool _started;
        private static int _applyFailures;

        private sealed class HookState
        {
            internal readonly object Sync = new object();
            internal IntPtr Source;
            internal byte[] Original;
            internal byte[] Jump;
            internal Action<object[]> CallOriginal;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool VirtualProtect(IntPtr address, UIntPtr size, uint protection, out uint oldProtection);

        public static void Start()
        {
            if (_started || IntPtr.Size != 8) return;
            _started = true;
            try
            {
                string config = File.Exists(ConfigPath) ? File.ReadAllText(ConfigPath) : "";
                Enabled[BombSite] = ReadEnabled(config, "bomb_sites");
                Enabled[TeammateName] = ReadEnabled(config, "teammate_names");
                Enabled[LoadingBackground] = ReadEnabled(config, "battle_loading_background");
                if (!Enabled[BombSite] && !Enabled[TeammateName] && !Enabled[LoadingBackground]) return;
                Thread thread = new Thread(InstallWhenReady);
                thread.IsBackground = true;
                thread.Name = "SsjjVisualCleanse";
                thread.Start();
                Loader.Log("[cleanse] 已读取画面净化开关: bomb=" + Enabled[BombSite] +
                           " teammate=" + Enabled[TeammateName] +
                           " loading=" + Enabled[LoadingBackground]);
            }
            catch (Exception ex) { Loader.Log("[cleanse] 启动失败: " + ex.Message); }
        }

        private static bool ReadEnabled(string json, string key)
        {
            if (string.IsNullOrEmpty(json)) return false;
            Match match = Regex.Match(json, "\"" + key + "\"\\s*:\\s*(true|false)", RegexOptions.IgnoreCase);
            return match.Success && string.Equals(match.Groups[1].Value, "true", StringComparison.OrdinalIgnoreCase);
        }

        private static void InstallWhenReady()
        {
            for (int attempt = 0; attempt < 400 && !_restored; attempt++)
            {
                if (Enabled[BombSite] && Hooks[BombSite] == null)
                    TryInstall(BombSite, "Assets.Sources.Info.Effect.SceneBufferEffect.Render.BreakPointEffectRender", "Init", 2);
                if (Enabled[TeammateName] && Hooks[TeammateName] == null)
                    TryInstall(TeammateName, "Assets.Sources.Info.Effect.PlayerHpBar.PlayerHpBarRender", "Init", 2);
                if (Enabled[LoadingBackground] && Hooks[LoadingBackground] == null)
                    TryInstall(LoadingBackground, "SSJJ.BattleLoading.BattleLoadingViewModel", "Start", 0);
                if ((!Enabled[BombSite] || Hooks[BombSite] != null) &&
                    (!Enabled[TeammateName] || Hooks[TeammateName] != null) &&
                    (!Enabled[LoadingBackground] || Hooks[LoadingBackground] != null)) return;
                Thread.Sleep(250);
            }
            if (!_restored) Loader.Log("[cleanse] 等待游戏显示组件超时；未安装的开关本局不生效");
        }

        private static Type FindType(string fullName)
        {
            foreach (Assembly assembly in AppDomain.CurrentDomain.GetAssemblies())
            {
                try
                {
                    Type found = assembly.GetType(fullName, false);
                    if (found != null) return found;
                }
                catch { }
            }
            return null;
        }

        private static void TryInstall(int kind, string fullName, string methodName, int argumentCount)
        {
            Type owner = FindType(fullName);
            if (owner == null) return;
            MethodInfo target = null;
            foreach (MethodInfo candidate in owner.GetMethods(All))
            {
                if (candidate.Name != methodName || candidate.IsStatic || candidate.ReturnType != typeof(void)) continue;
                ParameterInfo[] parameters = candidate.GetParameters();
                if (parameters.Length != argumentCount) continue;
                bool referencesOnly = true;
                foreach (ParameterInfo parameter in parameters)
                    referencesOnly &= !parameter.ParameterType.IsValueType && !parameter.ParameterType.IsByRef;
                if (referencesOnly) { target = candidate; break; }
            }
            if (target == null) return;
            try
            {
                Type[] signature = new Type[argumentCount + 1];
                signature[0] = owner;
                for (int i = 0; i < argumentCount; i++)
                    signature[i + 1] = target.GetParameters()[i].ParameterType;

                DynamicMethod original = new DynamicMethod("SsjjCleanseOriginal" + kind,
                    typeof(void), new[] { typeof(object[]) }, typeof(VisualCleanse).Module, true);
                ILGenerator origIl = original.GetILGenerator();
                for (int i = 0; i < signature.Length; i++)
                {
                    origIl.Emit(OpCodes.Ldarg_0);
                    origIl.Emit(OpCodes.Ldc_I4, i);
                    origIl.Emit(OpCodes.Ldelem_Ref);
                    origIl.Emit(OpCodes.Castclass, signature[i]);
                }
                origIl.Emit(OpCodes.Call, target);
                origIl.Emit(OpCodes.Ret);
                Action<object[]> origCall = (Action<object[]>)original.CreateDelegate(typeof(Action<object[]>));
                RuntimeHelpers.PrepareMethod(origCall.Method.MethodHandle);

                DynamicMethod entry = new DynamicMethod("SsjjCleanseEntry" + kind,
                    typeof(void), signature, typeof(VisualCleanse).Module, true);
                ILGenerator il = entry.GetILGenerator();
                LocalBuilder arguments = il.DeclareLocal(typeof(object[]));
                il.Emit(OpCodes.Ldc_I4, signature.Length);
                il.Emit(OpCodes.Newarr, typeof(object));
                il.Emit(OpCodes.Stloc, arguments);
                for (int i = 0; i < signature.Length; i++)
                {
                    il.Emit(OpCodes.Ldloc, arguments);
                    il.Emit(OpCodes.Ldc_I4, i);
                    il.Emit(OpCodes.Ldarg, i);
                    il.Emit(OpCodes.Stelem_Ref);
                }
                il.Emit(OpCodes.Ldc_I4, kind);
                il.Emit(OpCodes.Ldloc, arguments);
                il.Emit(OpCodes.Call, typeof(VisualCleanse).GetMethod("Dispatch", All));
                il.Emit(OpCodes.Ret);
                Type delegateType = signature.Length == 1 ? typeof(Action<>).MakeGenericType(signature) :
                    typeof(Action<,,>).MakeGenericType(signature);
                Delegate entryCall = entry.CreateDelegate(delegateType);
                RuntimeHelpers.PrepareMethod(entryCall.Method.MethodHandle);

                RuntimeHelpers.PrepareMethod(target.MethodHandle);
                IntPtr source = target.MethodHandle.GetFunctionPointer();
                byte[] originalBytes = new byte[12];
                Marshal.Copy(source, originalBytes, 0, originalBytes.Length);
                byte[] jump = JumpTo(entryCall.Method.MethodHandle.GetFunctionPointer());
                HookState hook = new HookState {
                    Source = source, Original = originalBytes, Jump = jump, CallOriginal = origCall
                };
                Pinned.Add(origCall);
                Pinned.Add(entryCall);
                lock (InstallLock)
                {
                    if (_restored) return;
                    Hooks[kind] = hook;
                    if (!WriteBytes(source, jump)) { Hooks[kind] = null; return; }
                }
                Loader.Log("[cleanse] 已安装显示 Hook: " + fullName + "." + methodName);
            }
            catch (Exception ex)
            {
                Loader.Log("[cleanse] 安装 " + fullName + " 失败: " + ex.GetType().Name + " " + ex.Message);
            }
        }

        private static byte[] JumpTo(IntPtr destination)
        {
            byte[] bytes = new byte[12];
            bytes[0] = 0x48; bytes[1] = 0xB8;
            long address = destination.ToInt64();
            for (int i = 0; i < 8; i++) bytes[i + 2] = (byte)(address >> (i * 8));
            bytes[10] = 0xFF; bytes[11] = 0xE0;
            return bytes;
        }

        private static bool WriteBytes(IntPtr address, byte[] bytes)
        {
            if (address == IntPtr.Zero || bytes == null) return false;
            uint oldProtection;
            if (!VirtualProtect(address, (UIntPtr)16, PageExecuteReadWrite, out oldProtection)) return false;
            try { Marshal.Copy(bytes, 0, address, bytes.Length); }
            catch { return false; }
            finally
            {
                uint unused;
                VirtualProtect(address, (UIntPtr)16, oldProtection, out unused);
            }
            return true;
        }

        public static void Dispatch(int kind, object[] args)
        {
            HookState hook = Hooks[kind];
            if (hook == null) return;
            lock (hook.Sync)
            {
                if (!WriteBytes(hook.Source, hook.Original)) return;
                try { hook.CallOriginal(args); }
                finally { if (!_restored) WriteBytes(hook.Source, hook.Jump); }
            }
            if (_restored) return;
            try
            {
                if (kind == BombSite) HideBombSite(args[2]);
                else if (kind == TeammateName) HideTeammateName(args[0], args[1], args[2]);
                else if (kind == LoadingBackground) HideLoadingBackground(args[0]);
            }
            catch (Exception ex)
            {
                if (Interlocked.Increment(ref _applyFailures) <= 3)
                    Loader.Log("[cleanse] 应用显示选项失败: " + ex.GetType().Name + " " + ex.Message);
            }
        }

        private static object Member(object instance, string name)
        {
            if (instance == null) return null;
            Type type = instance.GetType();
            FieldInfo field = type.GetField(name, All);
            if (field != null) return field.GetValue(instance);
            PropertyInfo property = type.GetProperty(name, All);
            return property == null ? null : property.GetValue(instance, null);
        }

        private static object Child(object root, string path)
        {
            object transform = Member(root, "transform");
            if (transform == null) return null;
            MethodInfo find = transform.GetType().GetMethod("Find", new[] { typeof(string) });
            return find == null ? null : find.Invoke(transform, new object[] { path });
        }

        private static void SetActive(object component, bool active)
        {
            object gameObject = Member(component, "gameObject");
            if (gameObject == null) return;
            MethodInfo setActive = gameObject.GetType().GetMethod("SetActive", new[] { typeof(bool) });
            if (setActive != null) setActive.Invoke(gameObject, new object[] { active });
        }

        private static void HideBombSite(object effectObject)
        {
            // The prefab's GameObject child is the white world disk; Canvas/Point is the screen marker.
            SetActive(Child(effectObject, "GameObject"), false);
            SetActive(Child(effectObject, "Canvas/Point"), false);
        }

        private static void DisableText(object root, string path)
        {
            object child = Child(root, path);
            Type textType = FindType("UnityEngine.UI.Text");
            if (child == null || textType == null) return;
            MethodInfo getComponent = child.GetType().GetMethod("GetComponent", new[] { typeof(Type) });
            object text = getComponent == null ? null : getComponent.Invoke(child, new object[] { textType });
            if (text == null) return;
            PropertyInfo enabled = text.GetType().GetProperty("enabled", All);
            if (enabled != null) enabled.SetValue(text, false, null);
        }

        private static void HideTeammateName(object hpBar, object player, object effectObject)
        {
            // HpBarName.Init already asked the game whether this player is friendly.
            // Reuse that answer so early UI creation does not depend on a ready local team id.
            object renderers = Member(hpBar, "_updateList");
            if (renderers is IEnumerable)
            {
                foreach (object renderer in (IEnumerable)renderers)
                {
                    if (renderer == null || renderer.GetType().Name != "HpBarName") continue;
                    object friendly = Member(renderer, "_isFriendly");
                    if (friendly is bool && (bool)friendly)
                    {
                        DisableText(effectObject, "ScreenSpace/NameText");
                        DisableText(effectObject, "WorldSpace/NameText");
                        return;
                    }
                }
            }
            // A teammate can lack the friendly flag, so also compare the current team.
            object basic = Member(player, "basicInfo");
            object data = Member(basic, "Current");
            object team = Member(data, "Team");
            Type condition = FindType("Assets.Sources.Modules.Ui.UiEventCondition.UiIEventCondition");
            MethodInfo getMyTeam = condition == null ? null : condition.GetMethod("Get_uiMyPlayer_Team", All);
            if (!(team is int) || getMyTeam == null) return;
            int myTeam = (int)getMyTeam.Invoke(null, null);
            if (myTeam <= 0)
            {
                MethodInfo getCameraTeam = condition.GetMethod("Get_cameraOwnerData_Team", All);
                if (getCameraTeam != null) myTeam = (int)getCameraTeam.Invoke(null, null);
            }
            if (myTeam <= 0 || (int)team != myTeam) return;
            DisableText(effectObject, "ScreenSpace/NameText");
            DisableText(effectObject, "WorldSpace/NameText");
        }

        private static void HideLoadingBackground(object viewModel)
        {
            foreach (string name in new[] { "Back", "RpgBack" })
            {
                object image = Member(viewModel, name);
                if (image == null) continue;
                PropertyInfo enabled = image.GetType().GetProperty("enabled", All);
                if (enabled != null) enabled.SetValue(image, false, null);
            }
        }

        public static int Restore()
        {
            int count = 0;
            lock (InstallLock)
            {
                _restored = true;
                foreach (HookState hook in Hooks)
                {
                    if (hook == null) continue;
                    lock (hook.Sync)
                    {
                        if (WriteBytes(hook.Source, hook.Original)) count++;
                    }
                }
            }
            return count;
        }
    }
}
