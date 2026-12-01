@echo off
setlocal
set PYTHONDONTWRITEBYTECODE=1
set PYTHONUTF8=1
cd /d "%~dp0"
if not defined PYTHON_EXE set "PYTHON_EXE=python"
echo Bounty daily: main city entry, current preset team, fight and rewards.
echo Wait 1s, hold skill 2 up to 4s, then skill 1 only if not cleared.
echo ESC / Ctrl+C = STOP. Skills are released on stop.
"%PYTHON_EXE%" -B -u bounty_daily.py --run
echo.
echo Finished. Press any key to close.
pause >nul
endlocal
