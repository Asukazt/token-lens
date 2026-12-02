@echo off
setlocal
set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe"
if not exist "%PY%" set "PY=pythonw"
if not defined API_BALANCE_DATA_DIR if exist "%USERPROFILE%\.codex\token-lens\config.json" set "API_BALANCE_DATA_DIR=%USERPROFILE%\.codex\token-lens"
start "" "%PY%" "%~dp0widget_v2.py" --plugin-config "%USERPROFILE%\.codex\config.toml" --recover-hidden
