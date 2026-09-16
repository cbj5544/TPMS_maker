@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || goto :failed

git status
if errorlevel 1 goto :failed
git symbolic-ref --quiet HEAD | findstr /X /C:"refs/heads/main" >nul
if errorlevel 1 goto :wrong_branch

set "LOCAL_CHANGES="
for /f "delims=" %%L in ('git status --porcelain') do set "LOCAL_CHANGES=1"
if not defined LOCAL_CHANGES goto :pull
echo [WARNING] Uncommitted changes exist. Rebase may refuse to proceed.
echo Your files will not be automatically overwritten or stashed.
choice /C YN /N /M "Continue with pull? (Y/N): "
if errorlevel 2 goto :cancelled
if not errorlevel 1 goto :failed

:pull
git pull --rebase origin main
if errorlevel 1 goto :pull_failed
git status
if errorlevel 1 goto :failed
echo Download completed successfully.
pause
exit /b 0

:wrong_branch
echo [ERROR] Switch to main before running this script.
goto :failed
:pull_failed
echo [ERROR] Pull stopped. Resolve local changes or conflicts manually.
echo No automatic overwrite was performed.
goto :failed
:cancelled
echo Download cancelled.
pause
exit /b 0
:failed
echo [ERROR] Download stopped. Review the error above.
pause
exit /b 1