@echo off
setlocal
cd /d "%~dp0.."

set "VENV_PY=.venv\Scripts\python.exe"
if exist "%VENV_PY%" (
    "%VENV_PY%" -m agent_switch %*
    goto :eof
)

set "PYTHONPATH=%CD%\src;%PYTHONPATH%"
where python >nul 2>nul
if %errorlevel%==0 (
    python -m agent_switch %*
    goto :eof
)

echo [AgentSwitch] Python not found. Run scripts\install_windows.ps1 first.
pause
