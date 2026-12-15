@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if defined MEMORY_BUTLER_PYTHON (
  "%MEMORY_BUTLER_PYTHON%" -B "%~dp0scripts\memory_cli.py" %*
  exit /b %errorlevel%
)
where python >nul 2>nul
if not errorlevel 1 (
  python -B "%~dp0scripts\memory_cli.py" %*
  exit /b %errorlevel%
)
py -3 -B "%~dp0scripts\memory_cli.py" %*
exit /b %errorlevel%
