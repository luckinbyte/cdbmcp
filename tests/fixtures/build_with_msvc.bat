@echo off
REM Build the fixture with the D-drive MSVC Build Tools (sets INCLUDE/LIB/PATH).
call D:\BuildTools\VC\Auxiliary\Build\vcvars64.bat
if errorlevel 1 (
    echo [build] vcvars64.bat failed
    exit /b 1
)
cd /d "%~dp0"
cl /nologo /Zi /Od /EHsc /GR /utf-8 /std:c++17 /D_CRT_SECURE_NO_WARNINGS ^
   /Fe:target.exe /Fd:target.pdb target.cpp
if errorlevel 1 (
    echo [build] cl failed
    exit /b 1
)
echo [build] ok
dir /b target.exe target.pdb
