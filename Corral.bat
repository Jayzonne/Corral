@echo off
setlocal
cd /d "%~dp0"
set "VENV=%LOCALAPPDATA%\Corral\python"
if exist "%VENV%\ok" goto run
set "PY="
py -3 -c "import sys" >nul 2>&1
if %errorlevel%==0 set "PY=py -3"
if defined PY goto found
python -c "import sys" >nul 2>&1
if %errorlevel%==0 set "PY=python"
:found
if not defined PY (
  echo Python 3 was not found. Install it from https://www.python.org/downloads/ then run this file again.
  pause
  exit /b 1
)
echo First run: setting up Corral...
%PY% -m venv "%VENV%"
if errorlevel 1 goto fail
"%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -q psutil==7.2.2
if errorlevel 1 goto fail
echo ok> "%VENV%\ok"
:run
if not "%~1"=="" (
  "%VENV%\Scripts\python.exe" "%~dp0corral_agent.py" %*
  exit /b
)
start "" "%VENV%\Scripts\pythonw.exe" "%~dp0corral.py"
exit /b 0
:fail
echo.
echo Setup failed. Check your internet connection, then run this file again.
pause
exit /b 1
