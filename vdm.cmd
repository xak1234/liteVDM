@echo off
setlocal
set "console=py.exe"
set "gui=pyw.exe"
set "selector=-3"
set "envdir=%VIRTUAL_ENV%"
if exist "%~dp0.venv\Scripts\pythonw.exe" set "envdir=%~dp0.venv"
if defined envdir (
    set "console=%envdir%\Scripts\python.exe"
    set "gui=%envdir%\Scripts\pythonw.exe"
    set "selector="
)
"%console%" %selector% -c "import sys, PIL; sys.exit(sys.version_info < (3, 11) or int(PIL.__version__.split('.')[0]) < 13)" >nul 2>&1
if errorlevel 1 (
    echo liteVDM requires Python 3.11 or newer and Pillow 13 or newer.
    echo See the install steps in README.md, then run vdm.cmd again.
    exit /b 1
)
start "" "%gui%" %selector% "%~dp0vdm.py"
