@echo off
setlocal
set PYTHONDONTWRITEBYTECODE=1
set PYTHONUTF8=1
cd /d "%~dp0"
if not defined PYTHON_EXE set "PYTHON_EXE=python"
echo Starting stamina cleanup. Keep the game in the main town. Press ESC or Ctrl+C to stop.
"%PYTHON_EXE%" -B -u clear_stamina.py --run
echo.
echo Finished. Press any key to close this window.
pause >nul
endlocal
