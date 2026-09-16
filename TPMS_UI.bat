@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
set "SCRIPT_DIR=%~dp0"
set "PY_EXE="

if exist "%SCRIPT_DIR%.venv\Scripts\python.exe" set "PY_EXE=%SCRIPT_DIR%.venv\Scripts\python.exe"
if not defined PY_EXE if exist "%USERPROFILE%\anaconda3\envs\tpms\python.exe" set "PY_EXE=%USERPROFILE%\anaconda3\envs\tpms\python.exe"
if not defined PY_EXE if exist "%USERPROFILE%\miniconda3\envs\tpms\python.exe" set "PY_EXE=%USERPROFILE%\miniconda3\envs\tpms\python.exe"
if not defined PY_EXE if exist "%USERPROFILE%\.conda\envs\tpms\python.exe" set "PY_EXE=%USERPROFILE%\.conda\envs\tpms\python.exe"
if not defined PY_EXE if exist "%ProgramData%\anaconda3\envs\tpms\python.exe" set "PY_EXE=%ProgramData%\anaconda3\envs\tpms\python.exe"
if not defined PY_EXE if exist "%ProgramData%\miniconda3\envs\tpms\python.exe" set "PY_EXE=%ProgramData%\miniconda3\envs\tpms\python.exe"

if not defined PY_EXE (
    echo [ERROR] Project .venv or 'tpms' conda environment Python was not found.
    pause
    exit /b 1
)

pushd "%SCRIPT_DIR%"
"%PY_EXE%" "%SCRIPT_DIR%ui.py"
set "EXIT_CODE=%ERRORLEVEL%"
popd

if not "%EXIT_CODE%"=="0" pause
exit /b %EXIT_CODE%
