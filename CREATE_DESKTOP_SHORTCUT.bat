@echo off
rem RDNA 4 Sweet-Spot Tuner - creates a desktop + Start menu shortcut with the SpawnItems logo.
rem Run it once from the tuner folder. After that you start the tuner from the desktop / Start menu and never need
rem to open this folder again. If you MOVE the folder later, run this file again (and re-run the tuner once so the
rem logon task finds its values in the new place).
setlocal
cd /d "%~dp0"
set "EXE=%~dp0RX9070XT_SweetSpot_Tuner.exe"
if not exist "%EXE%" (
  echo.
  echo  RX9070XT_SweetSpot_Tuner.exe not found in this folder.
  echo  Run this file from the extracted tuner folder ^(next to the exe and _internal^).
  echo.
  pause
  exit /b 1
)
set "SST_DIR=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$dir = $env:SST_DIR.TrimEnd('\');" ^
  "$exe = Join-Path $dir 'RX9070XT_SweetSpot_Tuner.exe';" ^
  "$ico = Join-Path $dir '_internal\assets\spawnitems.ico'; if (-not (Test-Path $ico)) { $ico = Join-Path $dir 'assets\spawnitems.ico' }; if (-not (Test-Path $ico)) { $ico = $exe };" ^
  "$sh = New-Object -ComObject WScript.Shell;" ^
  "$made = @();" ^
  "foreach ($where in [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')) {" ^
  "  if (-not $where) { continue };" ^
  "  $lnk = $sh.CreateShortcut((Join-Path $where 'RDNA 4 Sweet-Spot Tuner.lnk'));" ^
  "  $lnk.TargetPath = $exe; $lnk.WorkingDirectory = $dir; $lnk.IconLocation = $ico + ',0';" ^
  "  $lnk.Description = 'RDNA 4 Sweet-Spot Tuner (SpawnItems) - undervolt, VRAM and power limit tuning for AMD RX 9000';" ^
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
echo  Done. Start the tuner with "RDNA 4 Sweet-Spot Tuner" on your desktop or in the Start menu.
echo  Windows asks for administrator rights when it starts - the tuner needs them to change GPU settings.
echo  Fertig. Der Tuner startet jetzt ueber "RDNA 4 Sweet-Spot Tuner" auf dem Desktop oder im Startmenue.
echo.
pause
