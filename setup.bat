@echo off
rem Run once: makes ArtSuite's own Python environment in the "venv" folder.
cd /d "%~dp0"
set "PYTHON=python"
where py >nul 2>nul && set "PYTHON=py -3"
if not exist "venv\Scripts\python.exe" (
    %PYTHON% -m venv venv || goto failed
)
"venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
echo.
echo Done. Double-click ArtSuite.bat to start.
if not "%~1"=="/quiet" pause
exit /b 0

:failed
echo.
echo Setting up didn't work. ArtSuite needs Python 3.15 from https://www.python.org
echo and an internet connection for this step only.
if not "%~1"=="/quiet" pause
exit /b 1
