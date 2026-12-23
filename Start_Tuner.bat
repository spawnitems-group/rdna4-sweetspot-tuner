@echo off
setlocal
cd /d "%~dp0"
rem In the source folder an older build must never start unnoticed.
if not exist "engine\__init__.py" goto start
if not exist "Build_Windows.bat" goto start
set "SOURCE="
set "BUILT="
for /f "tokens=2 delims== " %%v in ('findstr /b "VERSION" "engine\__init__.py"') do set "SOURCE=%%~v"
if exist "dist\SweetSpot\VERSION.txt" set /p BUILT=<"dist\SweetSpot\VERSION.txt"
if not defined SOURCE goto start
if "%SOURCE%"=="%BUILT%" goto start
echo.
echo  SweetSpot %SOURCE% wird gebaut. Das dauert etwa eine Minute.
echo  Building SweetSpot %SOURCE%. This takes about a minute.
echo.
call "%~dp0Build_Windows.bat"
if errorlevel 1 (
  echo.
  echo  Der Build ist fehlgeschlagen. Eine alte Version wird nicht gestartet.
  echo  Bitte SweetSpot schliessen und erneut versuchen.
  echo  The build failed. An older version will not be started.
  echo.
  pause
  exit /b 1
)
:start
if exist "dist\SweetSpot\SweetSpot.exe" (
  "dist\SweetSpot\SweetSpot.exe" %*
) else if exist "SweetSpot.exe" (
  "SweetSpot.exe" %*
) else (
  python sweetspot.py %*
)
exit /b %errorlevel%
