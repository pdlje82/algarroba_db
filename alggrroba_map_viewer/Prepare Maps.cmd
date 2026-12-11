@echo off
setlocal
cd /d "%~dp0"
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
