@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if "%~1"=="" goto view
if /i "%~1"=="--no-browser" goto view
goto prepare

:view
set "VIEWER_FLAGS=--open"
if /i "%~1"=="--no-browser" (
  set "VIEWER_FLAGS="
  echo Close this window or press Ctrl+C to stop the viewer.
)
echo Viewer folder: "%~dp0"
if exist "..\.venv\Scripts\python.exe" (
  "..\.venv\Scripts\python.exe" -B "%~dp0server.py" %VIEWER_FLAGS%
) else (
  py -3 -B "%~dp0server.py" %VIEWER_FLAGS%
)
if errorlevel 1 (
  pause
  exit /b 1
)
exit /b 0

:prepare
set "QT_QPA_PLATFORM=offscreen"
if not defined QGIS_PYTHON (
  if exist "C:\Program Files\QGIS_3.40.6\bin\python-qgis-ltr.bat" set "QGIS_PYTHON=C:\Program Files\QGIS_3.40.6\bin\python-qgis-ltr.bat"
)
if not defined QGIS_PYTHON (
  if exist "C:\Program Files\QGIS\bin\python-qgis-ltr.bat" set "QGIS_PYTHON=C:\Program Files\QGIS\bin\python-qgis-ltr.bat"
)
if not defined QGIS_PYTHON (
  echo Set QGIS_PYTHON to the full path of your QGIS Python launcher.
  exit /b 1
)
call "%QGIS_PYTHON%" "%~dp0prepare.py" %*
exit /b %errorlevel%
