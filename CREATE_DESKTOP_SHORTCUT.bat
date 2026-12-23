@echo off
rem Create shortcuts for the active build. Older extracted packages used RX9070XT_SweetSpot_Tuner.exe.
setlocal
cd /d "%~dp0"
set "SST_DIR=%~dp0"
if exist "%~dp0dist\SweetSpot\SweetSpot.exe" set "SST_DIR=%~dp0dist\SweetSpot\"
set "EXE=%SST_DIR%SweetSpot.exe"
if not exist "%EXE%" (
  echo.
  echo  SweetSpot.exe not found in this folder.
  echo  Run this file from the extracted tuner folder ^(next to the exe and _internal^).
  echo.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$dir = $env:SST_DIR.TrimEnd('\');" ^
  "$exe = Join-Path $dir 'SweetSpot.exe';" ^
  "$ico = Join-Path $dir '_internal\assets\spawnitems.ico'; if (-not (Test-Path $ico)) { $ico = Join-Path $dir 'assets\spawnitems.ico' }; if (-not (Test-Path $ico)) { $ico = $exe };" ^
  "$sh = New-Object -ComObject WScript.Shell;" ^
  "$made = @();" ^
  "foreach ($where in [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')) {" ^
  "  if (-not $where) { continue };" ^
  "  $lnk = $sh.CreateShortcut((Join-Path $where 'SweetSpot Tuner.lnk'));" ^
  "  $lnk.TargetPath = $exe; $lnk.WorkingDirectory = $dir; $lnk.IconLocation = $ico + ',0';" ^
  "  $lnk.Description = 'SweetSpot Tuner (SpawnItems) - undervolt, VRAM and power limit tuning for AMD RDNA 2/3/4';" ^
  "  $lnk.Save(); $made += $lnk.FullName };" ^
  "$made | ForEach-Object { Write-Host ('  created: ' + $_) }"
if errorlevel 1 (
  echo.
  echo  The shortcut could not be created ^(see the message above^).
  echo.
  pause
  exit /b 1
)
echo.
echo  Done. Start the tuner with "SweetSpot Tuner" on your desktop or in the Start menu.
echo  Fertig. Der Tuner startet jetzt ueber "SweetSpot Tuner" auf dem Desktop oder im Startmenue.
echo.
pause
