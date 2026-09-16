@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0" || goto :failed

where git >nul 2>&1
if errorlevel 1 goto :git_missing

git rev-parse --is-inside-work-tree >nul 2>&1
if errorlevel 1 goto :not_repository

git remote get-url origin >nul 2>&1
if errorlevel 1 goto :no_origin

set "CURRENT_BRANCH="
for /f "delims=" %%B in ('git symbolic-ref --quiet --short HEAD 2^>nul') do set "CURRENT_BRANCH=%%B"
if /I not "%CURRENT_BRANCH%"=="main" goto :wrong_branch

git status
if errorlevel 1 goto :failed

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
echo [ERROR] This script must be run on the main branch.
echo Current branch: %CURRENT_BRANCH%
goto :failed
:git_missing
echo [ERROR] Git is not installed or is not available in PATH.
goto :failed
:not_repository
echo [ERROR] This file is not inside a Git repository.
goto :failed
:no_origin
echo [ERROR] The origin remote is not configured.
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
