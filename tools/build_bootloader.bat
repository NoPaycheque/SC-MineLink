@echo off
REM Re-installs PyInstaller with its launcher ("bootloader") compiled on this PC instead of the pre-built one.
REM Why: the stock launcher is byte-identical in every PyInstaller app, including lots of malware, so antivirus
REM machine-learning scanners (Elastic, SentinelOne, SecureAge, Defender's cloud ML...) flag apps built with it.
REM Needs the free Visual Studio C++ Build Tools:
REM   winget install Microsoft.VisualStudio.2022.BuildTools --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
setlocal
cd /d "%~dp0.."
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" (
  echo Visual Studio C++ Build Tools not found - see the comment at the top of this file.
  exit /b 1
)
for /f "usebackq delims=" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSDIR=%%i"
if not defined VSDIR (
  echo C++ build tools component missing in Visual Studio.
  exit /b 1
)
call "%VSDIR%\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
set PYINSTALLER_COMPILE_BOOTLOADER=1
for /f "usebackq delims=" %%v in (`.venv\Scripts\python.exe -c "import importlib.metadata as m; print(m.version('pyinstaller'))" 2^>nul`) do set "PIV=%%v"
if not defined PIV set "PIV=6.22.3"
echo Compiling the PyInstaller %PIV% launcher from source...
.venv\Scripts\python.exe -m pip install --disable-pip-version-check --force-reinstall --no-deps --no-cache-dir --no-binary pyinstaller "pyinstaller==%PIV%" || exit /b 1
.venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check "pyinstaller==%PIV%" || exit /b 1
.venv\Scripts\python.exe "%~dp0check_bootloader.py" || exit /b 1
endlocal
