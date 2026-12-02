// GGRelay —— 把 method=234 的 CSAuth3 挑战交给本进程里的 GameGuard 代答。
//
// 为什么必须放在战斗端里：
//   234 的应答不是能自己算的密文。GameguardDataHandler 收到 type=1 时只做一件事：
//   把后面那 76 字节交给 npgg，npgg 转给 GameMon，GameMon 再去
//   gameguard.issjj.com:2200 认证，nProtect 侧判定通过，战斗服才不踢。
//   而 npgg 只认「被 GameMon 认可的宿主」。实测：Python 进程里 LoadLibrary(npggNT64.des)
//   能成功，但导出调用 0.0ms 空转、:2200 一条流量都没有。战斗端里有 npgg 且没有
//   620 报错，是唯一能真正转发出去的宿主。
//
// 协议（一帧一问一答）：
//   请求  b"GG01" + 4 字节小端长度 + CSAuth3 payload
//   应答  b"OK  " / b"ERR " + 4 字节小端长度 + UTF-8 文本
//
// 注意：只用 GetModuleHandle 取已加载的 npgg，绝不 LoadLibrary，也绝不 FreeLibrary。
//       那条「替 GG 把模块拉起来」的路径会让模块在收尾阶段处于半死状态，
//       残留线程再进去就是 0xc0000005（npggNT64.des_unloaded + 0xfb3f）。

using System;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace SsjjRisk
{
    public static class GGRelay
    {
        const string PIPE_NAME = @"\\.\pipe\ssjj-gg-relay";
        const uint PIPE_ACCESS_DUPLEX = 0x00000003;
        const uint PIPE_TYPE_BYTE = 0x00000000;
        const uint PIPE_READMODE_BYTE = 0x00000000;
        const uint PIPE_WAIT = 0x00000000;
        const uint PIPE_UNLIMITED_INSTANCES = 255;
        const int ERROR_PIPE_CONNECTED = 535;
        const int BUFFER_SIZE = 64 * 1024;

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern IntPtr CreateNamedPipeW(string name, uint openMode, uint pipeMode,
                                              uint maxInstances, uint outSize, uint inSize,
                                              uint timeout);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool ConnectNamedPipe(IntPtr handle, IntPtr overlapped);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool DisconnectNamedPipe(IntPtr handle);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool ReadFile(IntPtr handle, IntPtr buffer, int toRead,
                                    out int read, IntPtr overlapped);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool WriteFile(IntPtr handle, byte[] buffer, int toWrite,
                                     out int written, IntPtr overlapped);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool CloseHandle(IntPtr handle);

        [DllImport("kernel32.dll", CharSet = CharSet.Ansi, SetLastError = true)]
        static extern IntPtr GetModuleHandleA(string name);

        [DllImport("kernel32.dll", CharSet = CharSet.Ansi, SetLastError = true)]
        static extern IntPtr GetProcAddress(IntPtr module, IntPtr ordinal);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        delegate void CsAuth3(IntPtr packet, uint size, uint server);

        static bool _started;
        static int _hits;

        /// <summary>启动管道服务线程。重复调用无害。</summary>
        public static void Start()
        {
            if (_started) return;
            _started = true;
            Thread worker = new Thread(Loop);
            worker.IsBackground = true;
            worker.Name = "ssjj-gg-relay";
            worker.Start();
            Loader.Log("[gg] 中继已启动: " + PIPE_NAME);
        }

        static int Ordinal()
        {
            try
            {
                string raw = Environment.GetEnvironmentVariable("SSJJ_GG_ORDINAL");
                int value;
                if (!string.IsNullOrEmpty(raw))
                {
                    string first = raw.Split(',')[0].Trim();
                    if (int.TryParse(first, out value) && value > 0) return value;
                }
            }
            catch { }
            return 3;
        }

        static string Feed(byte[] payload)
        {
            IntPtr module = GetModuleHandleA("npggNT64.des");
            if (module == IntPtr.Zero) module = GetModuleHandleA("npggNT.des");
            if (module == IntPtr.Zero) return "npgg 未加载";

            int ordinal = Ordinal();
            IntPtr fn = GetProcAddress(module, (IntPtr)ordinal);
            if (fn == IntPtr.Zero) return "ordinal" + ordinal + " 不存在";

            // 钉住模块，避免谁调 FreeLibrary 把它卸掉（卸载后回调就是 0xc0000005）
            try
            {
                IntPtr pinned;
                GetModuleHandleExA(1u, "npggNT64.des", out pinned);
            }
            catch { }

            IntPtr buffer = Marshal.AllocHGlobal(payload.Length);
            try
            {
                Marshal.Copy(payload, 0, buffer, payload.Length);
                CsAuth3 call = (CsAuth3)Marshal.GetDelegateForFunctionPointer(fn, typeof(CsAuth3));
                call(buffer, (uint)payload.Length, 0u);
            }
            finally
            {
                Marshal.FreeHGlobal(buffer);
            }
            _hits++;
            return "ordinal" + ordinal + " fed " + payload.Length + "B #" + _hits;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Ansi, SetLastError = true)]
        static extern bool GetModuleHandleExA(uint flags, string name, out IntPtr module);

        static void Loop()
        {
            while (true)
            {
                IntPtr pipe = IntPtr.Zero;
                try
                {
                    pipe = CreateNamedPipeW(PIPE_NAME, PIPE_ACCESS_DUPLEX,
                                            PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
                                            PIPE_UNLIMITED_INSTANCES, BUFFER_SIZE, BUFFER_SIZE, 0);
                    if (pipe == IntPtr.Zero || pipe == new IntPtr(-1))
                    {
                        Thread.Sleep(1000);
                        continue;
                    }
                    if (!ConnectNamedPipe(pipe, IntPtr.Zero) &&
                        Marshal.GetLastWin32Error() != ERROR_PIPE_CONNECTED)
                    {
                        CloseHandle(pipe);
                        continue;
                    }
                    Serve(pipe);
                }
                catch (Exception ex)
                {
                    Loader.Log("[gg] 中继异常: " + ex.GetType().Name + " " + ex.Message);
                }
                finally
                {
                    if (pipe != IntPtr.Zero && pipe != new IntPtr(-1))
                    {
                        try { DisconnectNamedPipe(pipe); CloseHandle(pipe); } catch { }
                    }
                }
            }
        }

        /// <summary>一次读满 count 字节（管道是字节流，可能被拆成多段）。</summary>
        static bool ReadExact(IntPtr pipe, byte[] buffer, int count)
        {
            GCHandle pin = GCHandle.Alloc(buffer, GCHandleType.Pinned);
            try
            {
                IntPtr baseAddr = pin.AddrOfPinnedObject();
                int done = 0;
                while (done < count)
                {
                    int read;
                    if (!ReadFile(pipe, IntPtr.Add(baseAddr, done), count - done,
                                  out read, IntPtr.Zero) || read <= 0)
                        return false;
                    done += read;
                }
                return true;
            }
            finally
            {
                pin.Free();
            }
        }

        static void Serve(IntPtr pipe)
        {
            byte[] header = new byte[8];
            if (!ReadExact(pipe, header, 8)) return;
            if (header[0] != (byte)'G' || header[1] != (byte)'G' ||
                header[2] != (byte)'0' || header[3] != (byte)'1')
                return;
            int length = header[4] | (header[5] << 8) | (header[6] << 16) | (header[7] << 24);
            if (length <= 0 || length > BUFFER_SIZE) return;

            byte[] payload = new byte[length];
            if (!ReadExact(pipe, payload, length)) return;

            string result;
            string status;
            try
            {
                result = Feed(payload);
                status = "OK  ";
            }
            catch (Exception ex)
            {
                result = ex.GetType().Name + ": " + ex.Message;
                status = "ERR ";
            }
            Loader.Log("[gg] " + result);

            byte[] text = Encoding.UTF8.GetBytes(result);
            byte[] response = new byte[8 + text.Length];
            Encoding.ASCII.GetBytes(status, 0, 4, response, 0);
            response[4] = (byte)(text.Length & 0xFF);
            response[5] = (byte)((text.Length >> 8) & 0xFF);
            response[6] = (byte)((text.Length >> 16) & 0xFF);
            response[7] = (byte)((text.Length >> 24) & 0xFF);
            Array.Copy(text, 0, response, 8, text.Length);
            int written;
            WriteFile(pipe, response, response.Length, out written, IntPtr.Zero);
        }
    }
}
