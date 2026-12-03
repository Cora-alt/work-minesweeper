@echo off
setlocal
pushd "%~dp0"
echo ====================================================
echo   Work Minesweeper - Starting Local Web UI...
echo   URL: http://127.0.0.1:8501
echo   Keep this window open while using the app.
echo ====================================================
if not exist ".venv\Scripts\streamlit.exe" (
    echo [ERROR] .venv not found. Please run: pip install -e .
    pause
    popd
    exit /b 1
)
start "" /min cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:8501"
".venv\Scripts\streamlit.exe" run "src\minesweeper\web_app.py" --server.address 127.0.0.1 --server.port 8501 --server.headless true --browser.gatherUsageStats false
popd
pause
