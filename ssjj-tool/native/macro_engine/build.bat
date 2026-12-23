@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "OUT_DIR=%SCRIPT_DIR%..\..\assets\macro"
if not exist "%OUT_DIR%" mkdir "%OUT_DIR%"

set "VCVARS=C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
if exist "%VCVARS%" goto :found_vc
echo [ERROR] vcvars64.bat not found at "%VCVARS%"
exit /b 1
:found_vc

call "%VCVARS%" >nul
if errorlevel 1 exit /b 1

rem vcvars may fail to register the Windows SDK (e.g. registry queries blocked by policy),
rem which surfaces as "fatal error C1083: windows.h: No such file or directory".
rem Append the newest Windows Kits 10 SDK include/lib dirs ourselves when they are missing.
set "SDK_ROOT=C:\Program Files (x86)\Windows Kits\10"
set "SDK_LIST=%SCRIPT_DIR%_sdk_ver.tmp"
dir /b /ad /o-n "%SDK_ROOT%\Include" > "%SDK_LIST%" 2>nul
for /f "delims=" %%V in ('type "%SDK_LIST%"') do call :try_sdk "%%V"
del /q "%SDK_LIST%" 2>nul

cl /nologo /LD /O2 /EHsc /std:c++17 /utf-8 /MT ^
    "%SCRIPT_DIR%macro_engine.cpp" ^
    /Fe:"%OUT_DIR%\macro_engine.dll" ^
    /Fo:"%SCRIPT_DIR%macro_engine.obj" ^
    user32.lib psapi.lib winmm.lib

if errorlevel 1 exit /b 1
del /q "%SCRIPT_DIR%macro_engine.obj" "%OUT_DIR%\macro_engine.lib" "%OUT_DIR%\macro_engine.exp" 2>nul
echo [OK] Built %OUT_DIR%\macro_engine.dll
exit /b 0

:try_sdk
if defined SSJJ_SDK_VER goto :eof
set "SSJJ_SDK_CAND=%~1"
if not exist "%SDK_ROOT%\Include\%SSJJ_SDK_CAND%\um\windows.h" goto :eof
set "SSJJ_SDK_VER=%SSJJ_SDK_CAND%"
set "INCLUDE=%INCLUDE%;%SDK_ROOT%\Include\%SSJJ_SDK_CAND%\ucrt;%SDK_ROOT%\Include\%SSJJ_SDK_CAND%\um;%SDK_ROOT%\Include\%SSJJ_SDK_CAND%\shared"
set "LIB=%LIB%;%SDK_ROOT%\Lib\%SSJJ_SDK_CAND%\ucrt\x64;%SDK_ROOT%\Lib\%SSJJ_SDK_CAND%\um\x64"
goto :eof
