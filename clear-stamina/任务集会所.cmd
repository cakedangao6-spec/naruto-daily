@echo off
setlocal
set PYTHONDONTWRITEBYTECODE=1
set PYTHONUTF8=1
cd /d "%~dp0"
if not defined PYTHON_EXE set "PYTHON_EXE=python"
echo Mission room: claim rewards and dispatch. No gold refresh. ESC / Ctrl+C = STOP.
"%PYTHON_EXE%" -B -u mission_daily.py --run
echo.
echo Finished. Press any key to close.
pause >nul
endlocal
