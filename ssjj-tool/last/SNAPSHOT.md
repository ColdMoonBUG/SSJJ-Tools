# v1.2.19 完整源码快照

本目录从上级 `ssjj-tool/` 当前工作树复制，包含 149 个源码、测试、构建脚本、文档和构建所需数据文件。它包含尚未提交的改动，因此不能用某个 Git 标签直接还原。逐文件 SHA256 见 [SNAPSHOT_MANIFEST.json](SNAPSHOT_MANIFEST.json)；[CHANGES.md](CHANGES.md) 是旧改动记录，现行复审结论见 [REVIEW.md](REVIEW.md)。

这里没有 EXE、ZIP、已编译 DLL/驱动、缓存、日志、账号配置、崩溃转储或 Git 历史。`protocol_client/`、`tools/probe_driver/`、`risk_config_minpatch.json` 和 `build_payload.cmd` 是保留供审查的实验材料，不参与普通版 EXE 打包。正式包由本目录的 `build_exe.py` 编译载荷和代理后生成。

复审可在本目录运行：

```powershell
python -m unittest discover -s tests -p 'test_*.py' -q
dotnet run --project tests\VisualCleanseHarness\VisualCleanseHarness.csproj -c Release
python build_exe.py --deploy --release
```

上级源码已通过 138 项 Python 测试、直播模式 C# 模拟数据测试和当前大厅资源的补丁生成校验，并完成 v1.2.19 EXE 与 ZIP 打包。真实大厅画面、对局最佳杀敌提示和检测问题仍需单独实测。
