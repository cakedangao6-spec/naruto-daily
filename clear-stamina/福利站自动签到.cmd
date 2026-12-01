@echo off
setlocal
set PYTHONDONTWRITEBYTECODE=1
set PYTHONUTF8=1
cd /d "%~dp0"
if not defined PYTHON_EXE set "PYTHON_EXE=python"
echo Community daily sign-in. Wait for loading, claim, then return to main city.
echo ESC / Ctrl+C = STOP.
"%PYTHON_EXE%" -B -u signin_daily.py --run
echo.
echo Finished. Press any key to close.
pause >nul
endlocal
