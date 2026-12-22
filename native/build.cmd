@echo off
rem Compiles build\native\YAHVThumbnails.dll with the Visual Studio C++ tools.
setlocal
cd /d "%~dp0.."
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" goto :missing
for /f "usebackq delims=" %%i in (`"%VSWHERE%" -products * -latest -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VS=%%i"
if not defined VS goto :missing
call "%VS%\VC\Auxiliary\Build\vcvars64.bat" >nul 2>&1 || exit /b 1
if not exist build\native mkdir build\native
cl /nologo /std:c++17 /O2 /W4 /EHsc /MT /LD /DUNICODE /D_UNICODE native\thumbnails.cpp ^
  /Fobuild\native\ /Febuild\native\YAHVThumbnails.dll ^
  /link /DEF:native\thumbnails.def shlwapi.lib gdi32.lib ole32.lib
exit /b %errorlevel%
:missing
echo Visual Studio Build Tools with the "Desktop development with C++" workload are required. 1>&2
exit /b 1
