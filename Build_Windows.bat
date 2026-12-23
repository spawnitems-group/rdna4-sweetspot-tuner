@echo off
setlocal
cd /d "%~dp0"
rem Isolated, offline v4 build. A failed native build must never reuse stale executables.
if not defined SST_PYTHON set "SST_PYTHON=python"
where cl.exe >nul 2>nul
if not errorlevel 1 goto ready
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" goto no_compiler
for /f "usebackq tokens=*" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSDIR=%%i"
if not defined VSDIR goto no_compiler
call "%VSDIR%\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 exit /b 1
:ready
set "OUT=build\native"
if not exist "%OUT%" mkdir "%OUT%"
if not exist "ADLX\SDK\ADLXHelper\Windows\Cpp\ADLXHelper.cpp" (
  echo AMD ADLX SDK v2.0 missing. See MAINTENANCE.md.
  exit /b 1
)
"%SST_PYTHON%" make_version_info.py "%OUT%" || exit /b 1
for %%t in (rdna4_adlx_bridge rdna4_stress rdna4_aiprobe) do (
  rc.exe /nologo /fo "%OUT%\%%t.res" "%OUT%\%%t.rc" || exit /b 1
)
set "RES_BRIDGE=%OUT%\rdna4_adlx_bridge.res"
set "RES_STRESS=%OUT%\rdna4_stress.res"
set "RES_AIPROBE=%OUT%\rdna4_aiprobe.res"
set "FLAGS=/nologo /EHsc /O2 /MT /std:c++17 /utf-8 /Fo%OUT%/"
cl.exe %FLAGS% /I ADLX rdna4_adlx_bridge.cpp ADLX\SDK\ADLXHelper\Windows\Cpp\ADLXHelper.cpp ADLX\SDK\Platform\Windows\WinAPIs.cpp %RES_BRIDGE% /Fe:%OUT%\rdna4_adlx_bridge.exe || exit /b 1
cl.exe %FLAGS% /I third_party\vulkan rdna4_stress.cpp %RES_STRESS% /Fe:%OUT%\rdna4_stress.exe || exit /b 1
cl.exe %FLAGS% rdna4_aiprobe.cpp %RES_AIPROBE% /Fe:%OUT%\rdna4_aiprobe.exe || exit /b 1
"%SST_PYTHON%" -m PyInstaller --noconfirm --onedir --noupx --console --hide-console hide-early --version-file "%OUT%\version_info.txt" --icon assets\spawnitems.ico --add-data "assets;assets" --exclude-module PIL --exclude-module numpy --exclude-module setuptools  --name SweetSpot sweetspot.py || exit /b 1
for %%t in (rdna4_adlx_bridge rdna4_stress rdna4_aiprobe) do copy /y "%OUT%\%%t.exe" "dist\SweetSpot\" >nul || exit /b 1
if not exist "dist\SweetSpot\backends\linux" mkdir "dist\SweetSpot\backends\linux" || exit /b 1
copy /y "backends\linux\README.md" "dist\SweetSpot\backends\linux\" >nul || exit /b 1
if not exist "dist\SweetSpot\docs\brand" mkdir "dist\SweetSpot\docs\brand" || exit /b 1
for %%f in (banner.png social.png icon.svg icon-512.png) do copy /y "docs\brand\%%f" "dist\SweetSpot\docs\brand\" >nul || exit /b 1
copy /y "BRAND.md" "dist\SweetSpot\" >nul || exit /b 1
for %%f in (README.md LICENSE ARCHITECTURE.md MAINTENANCE.md CHANGELOG.md CREATE_DESKTOP_SHORTCUT.bat Simulation.bat ai_stress.py) do if exist "%%f" copy /y "%%f" "dist\SweetSpot\" >nul
if not exist "dist\SweetSpot\docs" mkdir "dist\SweetSpot\docs"
for %%f in (QUICKSTART.md QUICKSTART_DE.md FAQ.md VALIDATION.md SIMULATIONS.md simulation-42.txt simulation-43.txt fleet-43.txt sweetspot-history.png sweetspot-dark.png sweetspot-light.png sweetspot-fan.png sweetspot-result.png) do if exist "docs\%%f" copy /y "docs\%%f" "dist\SweetSpot\docs\" >nul
if exist sign_config.bat call sign_config.bat
if defined SIGN_CMD (
  for %%t in (dist\SweetSpot\*.exe) do %SIGN_CMD% /d "SweetSpot Tuner" "%%t" || exit /b 1
)
rem Written last. Start_Tuner.bat compares it with the source version.
for /f "tokens=2 delims== " %%v in ('findstr /b "VERSION" "engine\__init__.py"') do >"dist\SweetSpot\VERSION.txt" echo %%~v
echo Built dist\SweetSpot\SweetSpot.exe
exit /b 0
:no_compiler
echo MSVC x64 and Windows SDK required.
exit /b 1
