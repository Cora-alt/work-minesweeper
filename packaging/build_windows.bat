@echo off
setlocal
pushd "%~dp0\.."
echo ====================================================
echo   Building WorkMinesweeper Windows Portable EXE...
echo ====================================================
if not exist ".venv\Scripts\pyinstaller.exe" (
    echo [INFO] Installing desktop build tools...
    ".venv\Scripts\pip.exe" install -e ".[desktop]"
)
".venv\Scripts\pyinstaller.exe" --noconfirm --clean packaging\WorkMinesweeper.spec
if %errorlevel% neq 0 (
    echo [ERROR] Build failed.
    popd
    pause
    exit /b 1
)
echo [OK] Build complete: dist\WorkMinesweeper\WorkMinesweeper.exe
popd
pause
