@echo off
rem 重新编译注入载荷（SsjjRisk.dll）。必须在装有 .NET SDK 的机器上跑：
rem   risk\injector.py 的 csc_build() 会调用 dotnet SDK 的 Roslyn，
rem   并引用「游戏自带 mscorlib」编译（netstandard2.0 的产物在游戏 Mono 里查不到类）。
rem
rem 编译完成后会自动复制到 %LOCALAPPDATA%\ssjj-toolbox\risk_payload\，
rem 工具箱运行时从那里加载预编译载荷。
setlocal
cd /d "%~dp0"
echo === 构建载荷 ===
python -c "from risk import injector; lines, out = injector.build_payload(force=True); print('\n'.join(lines)); print('->', out)"
if errorlevel 1 goto :fail

echo.
echo === 核对产物里有没有 GGRelay 和 PIN 修复 ===
python -c "import os,sys; from risk.injector import payload_path; p=payload_path(); print('载荷:', p, os.path.getsize(p) if p else 'MISSING')"
for %%D in ("%LOCALAPPDATA%\ssjj-toolbox\risk_payload") do echo 运行目录: %%~fD

echo.
echo === 提示 ===
echo 1) 用官方启动器进局（不要用本地客户端），本注入不会影响谁说 234。
echo 2) 想验证 234 中继：%LOCALAPPDATA%\ssjj-toolbox\gg_mode.txt 写 relay，
echo    战斗端日志 %LOCALAPPDATA%\ssjj-toolbox\risk_inject.log 里应出现 [gg] 中继已启动。
exit /b 0

:fail
echo.
echo [X] 构建失败。常见原因：
echo   * 没有 .NET SDK（需要 dotnet.exe，Roslyn 的 csc.dll 在 sdk\<ver>\Roslyn\bincore\）
echo   * python 不在 PATH
exit /b 1
