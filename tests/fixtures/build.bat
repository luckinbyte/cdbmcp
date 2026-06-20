@echo off
REM Build the gdbwin test fixture (target.exe + target.pdb).
REM Prefers CMake (any generator); falls back to a direct cl.exe invocation.

setlocal
cd /d "%~dp0"

where cmake >nul 2>nul
if %errorlevel%==0 (
    echo [build] using cmake
    cmake -S . -B build -A x64
    if errorlevel 1 (
        echo [build] VS generator failed, retrying default generator
        cmake -S . -B build
        if errorlevel 1 goto :fail
    )
    cmake --build build --config Debug
    if errorlevel 1 goto :fail
    copy /y build\Debug\target.exe target.exe >nul
    copy /y build\Debug\target.pdb target.pdb >nul 2>nul
    echo [build] ok: target.exe
    exit /b 0
)

where cl >nul 2>nul
if %errorlevel%==0 (
    echo [build] using cl
    cl /nologo /Zi /Od /EHsc /GR /utf-8 /std:c++17 /D_CRT_SECURE_NO_WARNINGS /Fe:target.exe target.cpp
    if errorlevel 1 goto :fail
    echo [build] ok: target.exe
    exit /b 0
)

echo [build] need either cmake or cl ^(Developer Command Prompt^) on PATH.
goto :fail

:fail
exit /b 1
