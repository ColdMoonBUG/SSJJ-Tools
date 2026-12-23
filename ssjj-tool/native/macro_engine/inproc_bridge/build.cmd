@echo off
rem Build the SSJJ battle-client input-adapter bridge (needs the game Managed assemblies).
rem Usage:
rem   build.cmd                                        (uses Directory.Build.props defaults)
rem   build.cmd <ManagedDir> [AnalysisAssemblyDir]
rem Environment fallbacks: GameManagedDir / AnalysisAssemblyDir
setlocal
set "DIR=%~dp0"

set "GMD=%GameManagedDir%"
if "%GMD%"=="" if not "%~1"=="" set "GMD=%~1"
set "AAD=%AnalysisAssemblyDir%"
if "%AAD%"=="" if not "%~2"=="" set "AAD=%~2"

rem Only pass -p for values that are actually set: an empty command-line global property
rem would suppress the Directory.Build.props defaults.
set "EXTRA="
if not "%GMD%"=="" set "EXTRA=%EXTRA% -p:GameManagedDir=%GMD%"
if not "%AAD%"=="" set "EXTRA=%EXTRA% -p:AnalysisAssemblyDir=%AAD%"

if "%GMD%"=="" echo [HINT] No ManagedDir given: using Directory.Build.props defaults.
if "%AAD%"=="" echo [HINT] No AnalysisAssemblyDir given: Assembly-CSharp comes from the props default.

dotnet build "%DIR%InprocBridge.csproj" -c Release %EXTRA% -o "%DIR%bin"
if errorlevel 1 exit /b 1
echo [OK] %DIR%bin\SSJJMacroBridge.dll
exit /b 0
