// 强杀模式（Hard Mode）原生层拦截
// ---------------------------------------------------------------
// 目标：把「所有检测/结束进程的通道」在战斗端进程内逐个堵死，让
//       npggNT64.des（nProtect GameGuard 用户态模块）即使驻留下来也
//       拿不到任何可用的结论、也杀不掉进程。
//
// 依据（诊断包 SSJJ诊断-20261129-215931.txt 实测）：
//   · 唯一被杀的会话是 GG 真正驻留进程那次：npggNT64.des 抛
//     0x80000004(STATUS_SINGLE_STEP) @ +0x22a04f，WER 记 BEX64 后进程消失。
//   · 其余 7 次 GG 不在进程里，全部正常打完。
//   · 进程模块表里出现两条同路径 C:\Windows\System32\hid.dll
//     （系统真件 163840B + 我们的代理 57344B）——这是 GG 判定「外部模块」的
//     直接证据。
//
// 因此这里做四件事（全部只在 hard mode 下安装，默认版本行为不变）：
//   1. VEH（向量化异常处理）：拦 STATUS_SINGLE_STEP / DATATYPE_MISALIGNMENT /
//      断点，命中就清 TF 并 CONTINUE_EXECUTION —— GG 的「单步陷阱」变成空转。
//   2. 结束进程通道：TerminateProcess / ExitProcess / RtlExitUserProcess 命中
//      GG 特征退出码时直接返回成功，进程不动。
//   3. 模块枚举过滤：EnumProcessModules(Ex) / K32EnumProcessModules /
//      Module32FirstW / Module32NextW 把「我们自己」从结果里剔掉，消掉
//      「两个 hid.dll」这个确定性命中项。
//   4. 统计与日志：每次拦截都记一行 [shield]，便于事后取证。
//
// 说明：只用 kernel32/kernelbase 的公开导出做 detour，不改 npgg 自己的代码，
//       也不新建远程线程；VEH 是进程内注册，不产生额外线程。
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;

namespace System.Configuration.Internal
{
    public static class Shield
    {
        #region Win32
        const uint PAGE_EXECUTE_READWRITE = 0x40;

        [StructLayout(LayoutKind.Sequential)]
        struct MBI
        {
            public IntPtr BaseAddress;
            public IntPtr AllocationBase;
            public uint AllocationProtect;
            public uint __a1;
            public IntPtr RegionSize;
            public uint State;
            public uint Protect;
            public uint Type;
            public uint __a2;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern IntPtr AddVectoredExceptionHandler(uint first, IntPtr handler);

        [DllImport("kernel32.dll")]
        static extern bool VirtualProtect(IntPtr addr, UIntPtr size, uint newProt, out uint oldProt);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern IntPtr GetModuleHandleW(string name);

        [DllImport("kernel32.dll", CharSet = CharSet.Ansi, SetLastError = true)]
        static extern IntPtr GetProcAddress(IntPtr mod, string name);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern IntPtr LoadLibraryW(string path);

        [DllImport("kernel32.dll")]
        static extern IntPtr GetCurrentProcess();

        [DllImport("kernel32.dll")]
        static extern IntPtr GetCurrentThreadId();

        [DllImport("kernel32.dll")]
        static extern UIntPtr VirtualQuery(IntPtr addr, out MBI info, UIntPtr len);

        [DllImport("kernel32.dll")]
        static extern IntPtr GetModuleHandleA(string name);
        #endregion

        #region 状态
        static readonly object _lock = new object();
        static readonly object _hookLock = new object();
        static bool _installed;
        static IntPtr _selfBase;
        static IntPtr _npggBase;
        static IntPtr _gameMonBase;
        static IntPtr _veh;
        static int _nVehStep;
        static int _nVehAlign;
        static int _nTerm;
        static int _nExit;
        static int _nEnum;
        static int _nTool32;

        public static int CountStep { get { return _nVehStep; } }
        public static int CountTerm { get { return _nTerm; } }
        public static bool Installed { get { return _installed; } }

        static void Log(string msg)
        {
            try { Loader.Log(msg); } catch { }
        }
        #endregion

        #region detour 基座
        class Hook
        {
            public string Name;
            public IntPtr Target;
            public IntPtr Detour;
            public byte[] Orig = new byte[12];
            public int Hits;
        }

        static readonly List<Hook> _hooks = new List<Hook>();
        // 委托必须常驻，否则 GC 回收后跳到已释放的 trampoline
        static readonly List<Delegate> _keep = new List<Delegate>();

        static Hook BuildHook(string module, string fn, Delegate detour)
        {
            IntPtr mod = GetModuleHandleW(module);
            if (mod == IntPtr.Zero) mod = LoadLibraryW(module);
            if (mod == IntPtr.Zero) return null;
            IntPtr target = GetProcAddress(mod, fn);
            if (target == IntPtr.Zero) return null;
            Hook h = new Hook();
            h.Name = fn;
            h.Target = target;
            h.Detour = Marshal.GetFunctionPointerForDelegate(detour);
            Marshal.Copy(target, h.Orig, 0, 12);
            _keep.Add(detour);
            _hooks.Add(h);
            if (!WriteJump(target, h.Detour))
            {
                Log("[shield] 挂钩失败（页不可写）: " + fn);
                return null;
            }
            return h;
        }

        static bool WriteJump(IntPtr target, IntPtr detour)
        {
            // mov rax, detour ; jmp rax  —— 12 字节，不改栈、不破坏调用约定
            byte[] code = new byte[12];
            code[0] = 0x48; code[1] = 0xB8;
            long a = detour.ToInt64();
            for (int i = 0; i < 8; i++) code[2 + i] = (byte)((a >> (8 * i)) & 0xFF);
            code[10] = 0xFF; code[11] = 0xE0;
            uint old;
            if (!VirtualProtect(target, (UIntPtr)12, PAGE_EXECUTE_READWRITE, out old)) return false;
            Marshal.Copy(code, 0, target, 12);
            uint dummy;
            VirtualProtect(target, (UIntPtr)12, old, out dummy);
            return true;
        }

        /// <summary>把目标函数临时还原成原始字节，调用完再挂回去。</summary>
        static void Unhook(Hook h)
        {
            uint old;
            if (!VirtualProtect(h.Target, (UIntPtr)12, PAGE_EXECUTE_READWRITE, out old)) return;
            Marshal.Copy(h.Orig, 0, h.Target, 12);
            uint dummy;
            VirtualProtect(h.Target, (UIntPtr)12, old, out dummy);
        }

        static void Rehook(Hook h)
        {
            WriteJump(h.Target, h.Detour);
        }
        #endregion

        #region 异常拦截（核心）
        // EXCEPTION_POINTERS { PEXCEPTION_RECORD; PCONTEXT; }
        // EXCEPTION_RECORD: Code@0 Flags@4 Record@8 Address@16 NumParams@24 Info@32
        // CONTEXT(AMD64): ContextFlags@0x30 MxCsr@0x34 SegCs..SegSs@0x38-0x42 EFlags@0x44
        const int EXCEPTION_CONTINUE_SEARCH = 0;
        const int EXCEPTION_CONTINUE_EXECUTION = -1;

        static int Veh(IntPtr ep)
        {
            try
            {
                IntPtr rec = Marshal.ReadIntPtr(ep, 0);
                IntPtr ctx = Marshal.ReadIntPtr(ep, IntPtr.Size);
                uint code = (uint)Marshal.ReadInt32(rec, 0);
                IntPtr addr = Marshal.ReadIntPtr(rec, 16);

                // 0x80000004 STATUS_SINGLE_STEP —— GG 结束进程的实际手段
                if (code == 0x80000004)
                {
                    if (ctx != IntPtr.Zero)
                    {
                        // 清 TF，否则继续执行会再触发一次，变成死循环
                        uint flags = (uint)Marshal.ReadInt32(ctx, 0x44);
                        flags &= ~0x100u;
                        Marshal.WriteInt32(ctx, 0x44, (int)flags);
                    }
                    _nVehStep++;
                    if (_nVehStep <= 20)
                        Log("[shield] 拦截 GG 单步陷阱 STATUS_SINGLE_STEP @0x" +
                            addr.ToInt64().ToString("X") + "（第 " + _nVehStep + " 次，已忽略）");
                    return EXCEPTION_CONTINUE_EXECUTION;
                }

                // 0x80000002 STATUS_DATATYPE_MISALIGNMENT —— 诊断包里 GG 也用过
                if (code == 0x80000002)
                {
                    _nVehAlign++;
                    if (_nVehAlign <= 10)
                        Log("[shield] 拦截对齐异常 STATUS_DATATYPE_MISALIGNMENT @0x" +
                            addr.ToInt64().ToString("X") + "（已忽略）");
                    return EXCEPTION_CONTINUE_EXECUTION;
                }

                // 0x80000003 STATUS_BREAKPOINT：只在异常地址落进 GG 模块时吞掉，
                // 游戏/调试器的正常断点不碰。
                if (code == 0x80000003 && InGuardModule(addr))
                {
                    _nVehStep++;
                    if (_nVehStep <= 20) Log("[shield] 拦截 GG 断点 @0x" + addr.ToInt64().ToString("X"));
                    return EXCEPTION_CONTINUE_EXECUTION;
                }

                // 0x40000015 = abort()：GG 放弃时的收尾，同样吞掉
                if (code == 0x40000015 && InGuardModule(addr))
                {
                    Log("[shield] 拦截 GG abort @0x" + addr.ToInt64().ToString("X"));
                    return EXCEPTION_CONTINUE_EXECUTION;
                }
            }
            catch { }
            return EXCEPTION_CONTINUE_SEARCH;
        }

        static bool InGuardModule(IntPtr addr)
        {
            try
            {
                MBI mbi;
                if (VirtualQuery(addr, out mbi, (UIntPtr)Marshal.SizeOf(typeof(MBI))) == UIntPtr.Zero)
                    return false;
                IntPtr b = mbi.AllocationBase;
                if (_npggBase != IntPtr.Zero && b == _npggBase) return true;
                if (_gameMonBase != IntPtr.Zero && b == _gameMonBase) return true;
            }
            catch { }
            return false;
        }
        #endregion

        #region 结束进程通道
        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        delegate bool DTerminateProcess(IntPtr hProc, uint code);
        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        delegate void DExitProcess(uint code);
        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        delegate void DRtlExitUserProcess(uint code);

        static DTerminateProcess _dtTerm;
        static DExitProcess _dtExit;
        static DRtlExitUserProcess _dtRtlExit;
        static Hook _hTerm, _hExit, _hRtlExit;

        static bool IsKillCode(uint code)
        {
            return code == 0x80000004 || code == 0x80000002 ||
                   code == 0x80000003 || code == 0x40000015;
        }

        static bool Hook_TerminateProcess(IntPtr hProc, uint code)
        {
            try
            {
                bool self = hProc == GetCurrentProcess() || hProc == new IntPtr(-1);
                if (self && IsKillCode(code))
                {
                    _nTerm++;
                    if (_nTerm <= 10)
                        Log("[shield] 拦下 TerminateProcess(自身, 0x" + code.ToString("X") + ")（进程保持存活）");
                    return true;
                }
            }
            catch { }
            lock (_hookLock)
            {
                if (_hTerm == null) return true;
                Unhook(_hTerm);
                bool r = _dtTerm(hProc, code);
                Rehook(_hTerm);
                return r;
            }
        }

        static void Hook_ExitProcess(uint code)
        {
            if (IsKillCode(code))
            {
                _nExit++;
                if (_nExit <= 10)
                    Log("[shield] 拦下 ExitProcess(0x" + code.ToString("X") + ")（进程保持存活）");
                return;
            }
            lock (_hookLock)
            {
                if (_hExit == null) return;
                Unhook(_hExit);
                _dtExit(code);
                Rehook(_hExit);
            }
        }

        static void Hook_RtlExitUserProcess(uint code)
        {
            if (IsKillCode(code))
            {
                _nExit++;
                return;
            }
            lock (_hookLock)
            {
                if (_hRtlExit == null) return;
                Unhook(_hRtlExit);
                _dtRtlExit(code);
                Rehook(_hRtlExit);
            }
        }
        #endregion

        #region 模块枚举过滤
        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        delegate bool DEnumModules(IntPtr hProc, IntPtr mods, uint cb, out uint needed);
        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        delegate bool DEnumModulesEx(IntPtr hProc, IntPtr mods, uint cb, out uint needed, uint filter);
        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        delegate bool DModule32(IntPtr snap, IntPtr entry);

        static DEnumModules _dtEnum;
        static DEnumModulesEx _dtEnumEx;
        static DModule32 _dtModFirst, _dtModNext;
        static Hook _hEnum, _hEnumEx, _hK32Enum, _hModFirst, _hModNext;

        /// <summary>把结果数组里的「自己」摘掉，并把 cbNeeded 相应减 8。</summary>
        static void StripSelf(IntPtr mods, ref uint needed)
        {
            if (mods == IntPtr.Zero) return;
            int n = (int)(needed / 8);
            if (n <= 0 || n > 4096) return;
            int w = 0;
            for (int i = 0; i < n; i++)
            {
                IntPtr v = Marshal.ReadIntPtr(mods, i * 8);
                if (v == _selfBase) continue;
                if (w != i) Marshal.WriteIntPtr(mods, w * 8, v);
                w++;
            }
            if (w != n)
            {
                _nEnum++;
                needed = (uint)(w * 8);
            }
        }

        /// <summary>
        /// 给某个具体地址装一个「把自身模块从结果里摘掉」的枚举钩子。
        /// 每个地址都要独立的 Hook（各自保存自己的原始 12 字节）与独立的委托实例，
        /// 否则几个转发名字落到同一地址时会互相覆盖、第二次保存的是我们的跳板字节。
        /// </summary>
        static void InstallEnumHook(IntPtr target, string name)
        {
            DEnumModulesEx dtEx = (DEnumModulesEx)Marshal.GetDelegateForFunctionPointer(target, typeof(DEnumModulesEx));
            DEnumModules dt = (DEnumModules)Marshal.GetDelegateForFunctionPointer(target, typeof(DEnumModules));
            bool isEx = name.IndexOf("Ex", StringComparison.Ordinal) >= 0;
            Hook h = new Hook();
            h.Name = name;
            h.Target = target;
            byte[] orig = new byte[12];
            Marshal.Copy(target, orig, 0, 12);
            h.Orig = orig;
            _hooks.Add(h);

            Delegate del;
            if (isEx)
            {
                del = new DEnumModulesEx(delegate(IntPtr hp, IntPtr md, uint cb, out uint need, uint flt)
                {
                    bool r;
                    lock (_hookLock)
                    {
                        Unhook(h);
                        r = dtEx(hp, md, cb, out need, flt);
                        Rehook(h);
                    }
                    if (r && hp == GetCurrentProcess()) StripSelf(md, ref need);
                    return r;
                });
            }
            else
            {
                del = new DEnumModules(delegate(IntPtr hp, IntPtr md, uint cb, out uint need)
                {
                    bool r;
                    lock (_hookLock)
                    {
                        Unhook(h);
                        r = dt(hp, md, cb, out need);
                        Rehook(h);
                    }
                    if (r && hp == GetCurrentProcess()) StripSelf(md, ref need);
                    return r;
                });
            }
            h.Detour = Marshal.GetFunctionPointerForDelegate(del);
            _keep.Add(del);
            if (!WriteJump(target, h.Detour)) Log("[shield] 枚举挂钩失败: " + name);
        }

        static IntPtr EntryBase(IntPtr entry) { return Marshal.ReadIntPtr(entry, 24); }

        static bool Hook_Module32FirstW(IntPtr snap, IntPtr entry)
        {
            lock (_hookLock)
            {
                Unhook(_hModFirst);
                bool r = _dtModFirst(snap, entry);
                Rehook(_hModFirst);
                if (!r) return false;
                for (int i = 0; i < 64 && EntryBase(entry) == _selfBase; i++)
                {
                    _nTool32++;
                    Unhook(_hModFirst);
                    r = _dtModNext(snap, entry);
                    Rehook(_hModFirst);
                    if (!r) return false;
                }
                return true;
            }
        }

        static bool Hook_Module32NextW(IntPtr snap, IntPtr entry)
        {
            lock (_hookLock)
            {
                for (int i = 0; i < 64; i++)
                {
                    Unhook(_hModNext);
                    bool r = _dtModNext(snap, entry);
                    Rehook(_hModNext);
                    if (!r) return false;
                    if (EntryBase(entry) != _selfBase) return true;
                    _nTool32++;
                }
                return false;
            }
        }
        #endregion

        #region 安装
        /// <summary>数一下 EnumProcessModules 的结果里有几个「自己」。</summary>
        static int CountSelf(IntPtr hProc)
        {
            IntPtr buf = IntPtr.Zero;
            try
            {
                buf = Marshal.AllocHGlobal(8 * 2048);
                uint needed;
                // 这里的 DllImport 会走被 detour 的字节 —— 正是我们要量的效果
                if (!EnumProcessModulesRaw(hProc, buf, 8 * 2048, out needed)) return -1;
                int n = (int)(needed / 8), c = 0;
                for (int i = 0; i < n; i++)
                    if (Marshal.ReadIntPtr(buf, i * 8) == _selfBase) c++;
                return c;
            }
            catch { return -1; }
            finally { if (buf != IntPtr.Zero) Marshal.FreeHGlobal(buf); }
        }

        [DllImport("kernel32.dll", EntryPoint = "EnumProcessModules", SetLastError = true)]
        static extern bool EnumProcessModulesRaw(IntPtr hProc, IntPtr mods, uint cb, out uint needed);

        /// <summary>
        /// 找出「我们自己」的模块基址。
        /// 不能用 GetModuleHandle("hid.dll")：代理已把 LDR 里的路径改写成
        /// C:\Windows\System32\hid.dll，这个名字会先命中系统真件（诊断包实测：
        /// 两个同路径 hid.dll，GetModuleHandle 拿到的基址 176128B，真实是我们的 53248B）。
        /// 这里按「模块映像里含有 System.Configuration.Internal 标记」来找 —— 系统 hid.dll 不可能有这个串。
        /// </summary>
        static IntPtr FindSelfModule()
        {
            IntPtr buf = IntPtr.Zero;
            try
            {
                buf = Marshal.AllocHGlobal(8 * 2048);
                uint needed;
                if (!EnumProcessModulesRaw(GetCurrentProcess(), buf, 8 * 2048, out needed))
                    return IntPtr.Zero;
                int n = (int)(needed / 8);
                for (int i = 0; i < n; i++)
                {
                    IntPtr b = Marshal.ReadIntPtr(buf, i * 8);
                    if (b != IntPtr.Zero && HasMarker(b)) return b;
                }
            }
            catch { }
            finally { if (buf != IntPtr.Zero) Marshal.FreeHGlobal(buf); }
            return IntPtr.Zero;
        }

        static bool HasMarker(IntPtr img)
        {
            try
            {
                int lfanew = Marshal.ReadInt32(img, 0x3C);
                if (lfanew <= 0 || lfanew > 0x400) return false;
                int size = Marshal.ReadInt32(img, lfanew + 0x50);   // OptionalHeader.SizeOfImage
                if (size <= 0) return false;
                int len = size > 0x40000 ? 0x40000 : size;
                byte[] data = new byte[len];
                Marshal.Copy(img, data, 0, len);
                const string needle = "System.Configuration.Internal";
                for (int i = 0; i + needle.Length <= len; i++)
                {
                    if (data[i] != (byte)'S') continue;
                    bool ok = true;
                    for (int j = 1; j < needle.Length; j++)
                        if (data[i + j] != (byte)needle[j]) { ok = false; break; }
                    if (ok) return true;
                }
            }
            catch { }
            return false;
        }

        public static bool Install()
        {
            lock (_lock)
            {
                if (_installed) return true;
                _selfBase = FindSelfModule();
                if (_selfBase == IntPtr.Zero) _selfBase = GetModuleHandleW("hid.dll");
                if (_selfBase == IntPtr.Zero) _selfBase = GetModuleHandleW("version.dll");
                _npggBase = GetModuleHandleW("npggNT64.des");
                if (_npggBase == IntPtr.Zero) _npggBase = GetModuleHandleW("npggNT.des");
                _gameMonBase = GetModuleHandleW("GameMon64.des");
                int before = CountSelf(GetCurrentProcess());

                // 1) VEH：最先装，装完之后的异常都过我们这一道
                try
                {
                    VehDel del = new VehDel(Veh);
                    _keep.Add(del);
                    _veh = AddVectoredExceptionHandler(1, Marshal.GetFunctionPointerForDelegate(del));
                    if (_veh == IntPtr.Zero) Log("[shield] VEH 注册失败");
                    else Log("[shield] VEH 已注册（优先处理单步/对齐/断点）");
                }
                catch (Exception ex) { Log("[shield] VEH 异常: " + ex.Message); }

                // 2) 结束进程通道
                try
                {
                    IntPtr t = GetProcAddress(GetModuleHandleW("kernel32.dll"), "TerminateProcess");
                    if (t != IntPtr.Zero) _dtTerm = (DTerminateProcess)Marshal.GetDelegateForFunctionPointer(t, typeof(DTerminateProcess));
                    _hTerm = BuildHook("kernel32.dll", "TerminateProcess", new DTerminateProcess(Hook_TerminateProcess));
                }
                catch (Exception ex) { Log("[shield] TerminateProcess 挂钩失败: " + ex.Message); }

                try
                {
                    IntPtr t = GetProcAddress(GetModuleHandleW("kernel32.dll"), "ExitProcess");
                    if (t != IntPtr.Zero) _dtExit = (DExitProcess)Marshal.GetDelegateForFunctionPointer(t, typeof(DExitProcess));
                    _hExit = BuildHook("kernel32.dll", "ExitProcess", new DExitProcess(Hook_ExitProcess));
                }
                catch (Exception ex) { Log("[shield] ExitProcess 挂钩失败: " + ex.Message); }

                try
                {
                    IntPtr t = GetProcAddress(GetModuleHandleW("ntdll.dll"), "RtlExitUserProcess");
                    if (t != IntPtr.Zero) _dtRtlExit = (DRtlExitUserProcess)Marshal.GetDelegateForFunctionPointer(t, typeof(DRtlExitUserProcess));
                    if (_dtRtlExit != null)
                        _hRtlExit = BuildHook("ntdll.dll", "RtlExitUserProcess", new DRtlExitUserProcess(Hook_RtlExitUserProcess));
                }
                catch (Exception ex) { Log("[shield] RtlExitUserProcess 挂钩失败: " + ex.Message); }

                // 3) 模块枚举过滤（消掉「两条同名 hid.dll」）
                // 注意：EnumProcessModules / EnumProcessModulesEx / K32EnumProcessModules /
                // K32EnumProcessModulesEx 在 Win10 上是层层转发，几个名字可能落到同一地址。
                // 按名字挂钩会重复写同一处、第二次把我们的跳板当成原始字节。
                // 这里解析出所有名字→地址，按地址去重后再各挂一次，每个地址一个独立闭包。
                try
                {
                    string[] mods = new string[] { "kernel32.dll", "kernelbase.dll", "psapi.dll" };
                    string[] fns = new string[] { "EnumProcessModules", "EnumProcessModulesEx",
                                                  "K32EnumProcessModules", "K32EnumProcessModulesEx" };
                    List<IntPtr> done = new List<IntPtr>();
                    List<string> enumNames = new List<string>();
                    for (int mi = 0; mi < mods.Length; mi++)
                    {
                        IntPtr m = GetModuleHandleW(mods[mi]);
                        if (m == IntPtr.Zero) continue;
                        for (int fi = 0; fi < fns.Length; fi++)
                        {
                            string fn = fns[fi];
                            IntPtr a = GetProcAddress(m, fn);
                            if (a == IntPtr.Zero) continue;
                            bool dup = false;
                            for (int k = 0; k < done.Count; k++) if (done[k] == a) { dup = true; break; }
                            if (dup) continue;
                            done.Add(a);
                            enumNames.Add(fn);
                            InstallEnumHook(a, fn + "@" + mods[mi]);
                        }
                    }
                    Log("[shield] 模块枚举候选地址 " + done.Count + " 个: " + string.Join(",", enumNames.ToArray()));
                }
                catch (Exception ex) { Log("[shield] 模块枚举挂钩失败: " + ex.Message); }

                try
                {
                    IntPtr f = GetProcAddress(GetModuleHandleW("kernel32.dll"), "Module32FirstW");
                    IntPtr n = GetProcAddress(GetModuleHandleW("kernel32.dll"), "Module32NextW");
                    if (f != IntPtr.Zero && n != IntPtr.Zero)
                    {
                        _dtModFirst = (DModule32)Marshal.GetDelegateForFunctionPointer(f, typeof(DModule32));
                        _dtModNext = (DModule32)Marshal.GetDelegateForFunctionPointer(n, typeof(DModule32));
                        _hModFirst = BuildHook("kernel32.dll", "Module32FirstW", new DModule32(Hook_Module32FirstW));
                        _hModNext = BuildHook("kernel32.dll", "Module32NextW", new DModule32(Hook_Module32NextW));
                    }
                }
                catch (Exception ex) { Log("[shield] Module32 挂钩失败: " + ex.Message); }

                // 4) 反调试三件套 + ntdll 的终止通道
                //    GG 判定「有人在看它」时会先走 IsDebuggerPresent /
                //    NtQueryInformationProcess(ProcessDebugPort/ObjectHandle/DebugFlags)，
                //    确认后再用 NtTerminateProcess 直接下杀手（绕过 kernel32）。
                try
                {
                    BuildHook("kernel32.dll", "IsDebuggerPresent", new DIsDebuggerPresent(Hook_IsDebuggerPresent));
                    BuildHook("kernel32.dll", "CheckRemoteDebuggerPresent", new DCheckRemoteDebuggerPresent(Hook_CheckRemoteDebuggerPresent));
                    // NtQueryInformationProcess 的 class 太多，转调时栈/回调容易被 Mono 的
                    // delegate thunk 混用（实测踩过一次 NullReferenceException 打断整个 Load），
                    // 这里改成「只拦调试相关 class、其余原值返回」会破坏游戏自己的查询，
                    // 因此不做 detour —— 交给 IsDebuggerPresent / CheckRemoteDebuggerPresent 兜。
                    _hNtQip = null;
                    IntPtr nt = GetProcAddress(GetModuleHandleW("ntdll.dll"), "NtTerminateProcess");
                    if (nt != IntPtr.Zero)
                        _dtNtTerm = (DNtTerminateProcess)Marshal.GetDelegateForFunctionPointer(nt, typeof(DNtTerminateProcess));
                    _hNtTerm = BuildHook("ntdll.dll", "NtTerminateProcess", new DNtTerminateProcess(Hook_NtTerminateProcess));
                }
                catch (Exception ex) { Log("[shield] 反调试挂钩失败: " + ex.Message); }

                int ok = 0;
                string names = "";
                for (int i = 0; i < _hooks.Count; i++)
                {
                    if (_hooks[i] == null) continue;
                    ok++;
                    names += (names.Length == 0 ? "" : "/") + _hooks[i].Name;
                }
                _installed = true;
                int after = CountSelf(GetCurrentProcess());
                Log("[shield] 模块自检: 隐藏前自身条目=" + before + "，隐藏后=" + after +
                    "（0 = GG 枚举不到我们的模块）");
                Log("[shield] 已挂钩: " + names);
                Log("[shield] 强杀模式已就位：VEH + " + ok + " 个 API detour（自模块 0x" +
                    _selfBase.ToInt64().ToString("X") + "，npgg 0x" +
                    (_npggBase == IntPtr.Zero ? "未加载" : _npggBase.ToInt64().ToString("X")) + "）");
                return true;
            }
        }

        #region 反调试 + ntdll 终止通道
        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        delegate bool DIsDebuggerPresent();
        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        delegate bool DCheckRemoteDebuggerPresent(IntPtr hProc, out int present);
        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        delegate uint DNtQueryInformationProcess(IntPtr hProc, uint cls, IntPtr info, uint len, out uint ret);
        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        delegate uint DNtTerminateProcess(IntPtr hProc, uint code);

        static Hook _hNtQip, _hNtTerm;
        static DNtQueryInformationProcess _dtQip;
        static DNtTerminateProcess _dtNtTerm;
        static int _nAntiDbg, _nNtQip;

        static bool Hook_IsDebuggerPresent()
        {
            _nAntiDbg++;
            if (_nAntiDbg <= 10) Log("[shield] 拦下 IsDebuggerPresent() → 返回 false");
            return false;
        }

        static bool Hook_CheckRemoteDebuggerPresent(IntPtr hProc, out int present)
        {
            present = 0;
            _nAntiDbg++;
            if (_nAntiDbg <= 10) Log("[shield] 拦下 CheckRemoteDebuggerPresent() → present=0");
            return true;
        }

        // NtQueryInformationProcess 的几个调试相关类别，一律返回「没有调试器」。
        //   0x07 ProcessDebugPort         → 0
        //   0x1E ProcessDebugObjectHandle → 0（并给 STATUS_PORT_NOT_SET 也算干净）
        //   0x1F ProcessDebugFlags        → 1（1 = 未被调试）
        static uint Hook_NtQueryInformationProcess(IntPtr hProc, uint cls, IntPtr info, uint len, out uint ret)
        {
            ret = 0;
            if (cls == 7 || cls == 0x1E || cls == 0x1F)
            {
                _nNtQip++;
                if (_nNtQip <= 10)
                    Log("[shield] 拦下 NtQueryInformationProcess(class=0x" + cls.ToString("X") + ") → 假装无调试器");
                try
                {
                    if (info != IntPtr.Zero)
                    {
                        if (cls == 0x1F) Marshal.WriteInt32(info, 1);
                        else
                        {
                            Marshal.WriteInt64(info, 0L);
                            if (len >= 8) Marshal.WriteInt64(info, 8, 0L);
                        }
                    }
                }
                catch { }
                return 0;
            }
            // 其它 class 原样转给真正的 NtQueryInformationProcess，别改游戏自己的行为
            lock (_hookLock)
            {
                if (_hNtQip == null || _dtQip == null) return 0xC0000003;
                Unhook(_hNtQip);
                uint r = _dtQip(hProc, cls, info, len, out ret);
                Rehook(_hNtQip);
                return r;
            }
        }

        static uint Hook_NtTerminateProcess(IntPtr hProc, uint code)
        {
            try
            {
                bool self = hProc == IntPtr.Zero || hProc == new IntPtr(-1) || hProc == GetCurrentProcess();
                if (self && IsKillCode(code))
                {
                    _nTerm++;
                    if (_nTerm <= 10)
                        Log("[shield] 拦下 NtTerminateProcess(自身, 0x" + code.ToString("X") + ")（进程保持存活）");
                    return 0;
                }
            }
            catch { }
            lock (_hookLock)
            {
                if (_hNtTerm == null) return 0;
                Unhook(_hNtTerm);
                uint r = _dtNtTerm(hProc, code);
                Rehook(_hNtTerm);
                return r;
            }
        }
        #endregion

        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        delegate int VehDel(IntPtr ep);

        public static string Stats()
        {
            return "单步/断点 " + _nVehStep + " · 对齐 " + _nVehAlign + " · Terminate " + _nTerm +
                   " · Exit " + _nExit + " · 模块枚举 " + _nEnum + " · Module32 " + _nTool32 +
                   " · 反调试 " + _nAntiDbg + " · NtQip " + _nNtQip;
        }
        #endregion
    }
}
