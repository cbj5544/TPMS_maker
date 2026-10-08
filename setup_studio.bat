@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv
    if errorlevel 1 goto failure
)
".venv\Scripts\python.exe" -m pip install -r requirements-desktop.txt
if errorlevel 1 goto failure
echo TPMS Studio is ready. Double-click TPMS_Studio.bat.
popd
pause
exit /b 0
:failure
echo [ERROR] Setup failed. Python 3.12 is recommended. See the message above.
popd
pause
exit /b 1
