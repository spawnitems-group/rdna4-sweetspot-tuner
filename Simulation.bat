@echo off
setlocal
cd /d "%~dp0"
if exist "dist\SweetSpot\SweetSpot.exe" (
  start "" "dist\SweetSpot\SweetSpot.exe" --dry-run
) else if exist "SweetSpot.exe" (
  start "" "SweetSpot.exe" --dry-run
) else (
  python sweetspot.py --dry-run
)
exit /b %errorlevel%
