@echo off
setlocal
pushd "%~dp0"
if not exist ".venv\Scripts\minesweeper-desktop.exe" (
    echo [ERROR] Please run: .venv\Scripts\pip.exe install -e .[desktop]
    pause
    popd
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m minesweeper.desktop
popd
