@echo off
setlocal
set PYTHONDONTWRITEBYTECODE=1
set PYTHONUTF8=1
cd /d "%~dp0"
if not defined PYTHON_EXE set "PYTHON_EXE=python"
echo Read-only check. No clicks will be sent.
"%PYTHON_EXE%" -B -u clear_stamina.py --no-preview
echo.
echo Finished. Press any key to close this window.
pause >nul
endlocal
