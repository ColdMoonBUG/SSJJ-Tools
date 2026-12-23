using System;
using System.Collections.Generic;
using System.IO;
using Mono.Cecil;
using Mono.Cecil.Cil;

// 构建后检查并改写部分 ldstr 常量。Mono.Cecil 只在构建机运行。
//   1) 改程序集名 / 模块名
//   2) 扫描所有 ldstr 常量并替换匹配项；不会修改类型定义
//   3) 验证入口和运行时引用，防止代理与载荷失配
// 用法：Harden <dll> <out.dll> [asmName]
internal static class Program
{
    private static readonly Dictionary<string, string> StringMap = new()
    {
        // 只清「工具身份」类字符串；路径类不动，否则日志写不出来反而失去排查能力。
        ["SsjjRisk"] = "System.Configuration.Internal",
        ["VisualCleanse"] = "DisplayFilter",
        ["SprayMod"] = "DecalMapper",
        ["KillIconMod"] = "IconMapper",
        ["RoleMod"] = "AvatarMapper",
        ["LoadingBgMod"] = "SplashMapper",
        ["WeaponSwapper"] = "AssetMapper",
        ["KillFeedSimulator"] = "EventFeed",
        ["StreamerMode"] = "DisplayMask",
        ["InspectProbe"] = "EnvironmentProbe",
        ["InspectPlayback"] = "ReplayInspector",
        ["ExitGuard"] = "WindowGuard",
        ["Shield"] = "RuntimeGuard",
        ["gg-relay"] = "pipe.io",
    };

    private static int Main(string[] args)
    {
        if (args.Length < 2)
        {
            Console.Error.WriteLine("usage: Harden <in.dll> <out.dll> [asmName]");
            return 2;
        }

        string input = args[0];
        string output = args[1];
        string asmName = args.Length > 2 ? args[2] : null;

        var resolver = new DefaultAssemblyResolver();
        resolver.AddSearchDirectory(Path.GetDirectoryName(Path.GetFullPath(input)));
        var rp = new ReaderParameters { InMemory = true, ReadWrite = false, AssemblyResolver = resolver };

        using var module = ModuleDefinition.ReadModule(input, rp);

        var loader = module.GetType("System.Configuration.Internal.Loader");
        bool hasLoad = false;
        if (loader != null)
            foreach (var method in loader.Methods)
                if (method.Name == "Load" && method.IsStatic && method.Parameters.Count == 0)
                    hasLoad = true;
        if (!hasLoad)
        {
            Console.Error.WriteLine("载荷缺少 System.Configuration.Internal.Loader.Load()，代理无法启动");
            return 3;
        }
        foreach (var reference in module.AssemblyReferences)
        {
            string name = reference.Name;
            if (name.StartsWith("MonoMod", StringComparison.OrdinalIgnoreCase) ||
                name.StartsWith("Harmony", StringComparison.OrdinalIgnoreCase) ||
                name.Equals("Mono.Cecil", StringComparison.OrdinalIgnoreCase))
            {
                Console.Error.WriteLine("运行时载荷意外引用了构建/Hook 库: " + name);
                return 4;
            }
        }

        if (!string.IsNullOrEmpty(asmName))
        {
            module.Assembly.Name.Name = Path.GetFileNameWithoutExtension(asmName);
            module.Name = asmName;
        }

        int strings = 0, types = 0;
        foreach (var type in Walk(module.Types))
        {
            var full = type.FullName;
            foreach (var kv in StringMap)
            {
                if (full.Contains(kv.Key))
                {
                    // 类型改名代价高（会影响反射查找），这里只统计
                    types++;
                    break;
                }
            }

            if (!type.HasMethods) continue;
            foreach (var method in type.Methods)
            {
                if (!method.HasBody) continue;
                foreach (var ins in method.Body.Instructions)
                {
                    if (ins.OpCode != OpCodes.Ldstr) continue;
                    if (!(ins.Operand is string s)) continue;
                    foreach (var kv in StringMap)
                    {
                        if (s.Contains(kv.Key))
                        {
                            ins.Operand = s.Replace(kv.Key, kv.Value);
                            strings++;
                            break;
                        }
                    }
                }
            }
        }

        module.Write(output);
        Console.WriteLine($"harden ok: ldstr 替换 {strings} 处, 类型命中 {types} 处, asm={module.Assembly.Name.Name}");
        return 0;
    }

    private static IEnumerable<TypeDefinition> Walk(IEnumerable<TypeDefinition> types)
    {
        foreach (var t in types)
        {
            yield return t;
            foreach (var n in Walk(t.NestedTypes)) yield return n;
        }
    }
}
