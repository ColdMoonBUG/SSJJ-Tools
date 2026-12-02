@echo off
rem Build probe.sys (needs WDK 10.0.22621 + MSVC x64).
rem Output: probe.sys in this directory.
setlocal
set CLEXE="C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Tools\MSVC\14.44.35207\bin\Hostx64\x64\cl.exe"
set LINKEXE="C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Tools\MSVC\14.44.35207\bin\Hostx64\x64\link.exe"
set INC=C:\Program Files (x86)\Windows Kits\10\Include\10.0.22621.0
set FB=C:\Program Files (x86)\Windows Kits\10\Include\10.0.19041.0\shared
set LIB=C:\Program Files (x86)\Windows Kits\10\Lib\10.0.22621.0

cd /d "%~dp0"

echo === compile ===
%CLEXE% /nologo /c /GS- /utf-8 /kernel /D_AMD64_ /DAMD64 /DWIN32 /D_WIN64 /DNT=1 /DDBG=1 /I"%INC%\km" /I"%INC%\km\crt" /I"%INC%\shared" /I"%FB%" /I"%INC%\ucrt" probe.c /Fo:probe.obj
if errorlevel 1 goto fail

echo === link ===
%LINKEXE% /nologo /DRIVER /SUBSYSTEM:NATIVE /MACHINE:X64 /ENTRY:DriverEntry /OUT:probe.sys /LIBPATH:"%LIB%\km\x64" probe.obj ntoskrnl.lib hal.lib wdmsec.lib
if errorlevel 1 goto fail

echo [OK] probe.sys
dir /b probe.sys
exit /b 0

:fail
echo [X] build failed
exit /b 1
