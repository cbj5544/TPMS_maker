@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
set "SCRIPT_DIR=%~dp0"
set "PY_EXE=%SCRIPT_DIR%.venv\Scripts\python.exe"
if not exist "%PY_EXE%" (
    echo [ERROR] Run setup_studio.bat first.
    pause
    exit /b 1
)
pushd "%SCRIPT_DIR%"
"%PY_EXE%" -c "import PySide6, open3d, shapely, triangle, rtree" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Desktop dependencies are missing. Run setup_studio.bat.
    popd
    pause
    exit /b 1
)
start "TPMS Maker Studio" "%SCRIPT_DIR%.venv\Scripts\pythonw.exe" "%SCRIPT_DIR%desktop.py"
popd
