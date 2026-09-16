@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
set "SCRIPT_DIR=%~dp0"
set "PY_EXE="

rem --- Prefer the project virtual environment; keep Conda as a fallback ---
if exist "%SCRIPT_DIR%.venv\Scripts\python.exe" set "PY_EXE=%SCRIPT_DIR%.venv\Scripts\python.exe"
if not defined PY_EXE if exist "%USERPROFILE%\anaconda3\envs\tpms\python.exe" set "PY_EXE=%USERPROFILE%\anaconda3\envs\tpms\python.exe"
if not defined PY_EXE if exist "%USERPROFILE%\miniconda3\envs\tpms\python.exe" set "PY_EXE=%USERPROFILE%\miniconda3\envs\tpms\python.exe"
if not defined PY_EXE if exist "%USERPROFILE%\.conda\envs\tpms\python.exe" set "PY_EXE=%USERPROFILE%\.conda\envs\tpms\python.exe"
if not defined PY_EXE if exist "%ProgramData%\anaconda3\envs\tpms\python.exe" set "PY_EXE=%ProgramData%\anaconda3\envs\tpms\python.exe"
if not defined PY_EXE if exist "%ProgramData%\miniconda3\envs\tpms\python.exe" set "PY_EXE=%ProgramData%\miniconda3\envs\tpms\python.exe"

if not defined PY_EXE (
    echo [ERROR] Project .venv or 'tpms' conda environment Python was not found.
    echo Check the environment path with: conda env list
    echo Then update PY_EXE in this file if the environment is installed elsewhere.
    pause
    exit /b 1
)

echo [INFO] Using Python: %PY_EXE%

pushd "%SCRIPT_DIR%"
"%PY_EXE%" "%SCRIPT_DIR%batch.py" %*
set "EXIT_CODE=%ERRORLEVEL%"
popd

echo.
if "%EXIT_CODE%"=="0" (
    echo TPMS batch completed successfully.
) else (
    echo TPMS batch failed with exit code %EXIT_CODE%.
)

if not "%TPMS_NO_PAUSE%"=="1" pause
exit /b %EXIT_CODE%
