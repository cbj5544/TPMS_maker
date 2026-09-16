@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0" || goto :error_root

echo === Current Git status ===
git status
if errorlevel 1 goto :error_status

echo.
set "UPLOAD_CONFIRM="
set /p "UPLOAD_CONFIRM=Upload these changes to GitHub? (Y/N): "
if /i not "%UPLOAD_CONFIRM%"=="Y" goto :cancelled

echo.
set "UPLOAD_BRANCH="
for /f "delims=" %%B in ('git symbolic-ref --quiet HEAD 2^>nul') do set "UPLOAD_BRANCH=%%B"
if not "%UPLOAD_BRANCH%"=="refs/heads/main" goto :error_branch

echo === Staging changes ===
git add -A
if errorlevel 1 goto :error_add

echo.
echo === Staged files ===
git diff --cached --name-status
if errorlevel 1 goto :error_staged

git diff --cached --quiet
if errorlevel 2 goto :error_staged
if not errorlevel 1 goto :no_commit

set "COMMIT_MESSAGE="
set /p "COMMIT_MESSAGE=Commit message [Update project]: "
if not defined COMMIT_MESSAGE set "COMMIT_MESSAGE=Update project"

echo.
echo === Creating commit ===
setlocal EnableDelayedExpansion
git commit -m "!COMMIT_MESSAGE!"
if errorlevel 1 goto :error_commit
goto :pull

:no_commit
echo No staged changes. Skipping commit.

:pull
echo.
echo === Pulling origin/main with rebase ===
git pull --rebase origin main
if errorlevel 1 goto :error_pull

echo.
echo === Pushing origin/main ===
git push origin main
if errorlevel 1 goto :error_push

echo.
echo === Final Git status ===
git status
if errorlevel 1 goto :error_status
echo.
echo Upload completed successfully.
pause
exit /b 0

:cancelled
echo Upload cancelled.
pause
exit /b 0

:error_branch
echo [ERROR] Switch to main before uploading.
goto :failed

:error_root
echo [ERROR] Could not open the project folder.
goto :failed
:error_status
echo [ERROR] git status failed.
goto :failed
:error_add
echo [ERROR] git add failed.
goto :failed
:error_staged
echo [ERROR] Could not display staged files.
goto :failed
:error_commit
echo [ERROR] git commit failed.
goto :failed
:error_pull
echo [ERROR] git pull --rebase failed. Resolve the issue before pushing.
goto :failed
:error_push
echo [ERROR] git push failed.
goto :failed

:failed
echo The upload stopped at the failed step. Review the error above.
pause
exit /b 1
