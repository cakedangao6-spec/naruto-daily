@echo off
setlocal
set PYTHONDONTWRITEBYTECODE=1
set PYTHONUTF8=1
cd /d "%~dp0clear-stamina"
if not defined PYTHON_EXE set "PYTHON_EXE=python"
echo Daily tasks menu: choose one task, all tasks, or resume from a step.
echo 0 uses the open MuMu instance, or uses the configured MuMu instances.
echo ESC / Ctrl+C = STOP ALL.
"%PYTHON_EXE%" -B -u daily_all.py --menu %*
set "DAILY_EXIT_CODE=%ERRORLEVEL%"
echo.
if "%DAILY_EXIT_CODE%"=="0" (echo Menu closed or selected tasks finished.) else (echo See the account and task status above.)
echo Press any key to close.
pause >nul
endlocal & exit /b %DAILY_EXIT_CODE%
