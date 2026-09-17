@echo off
setlocal EnableExtensions EnableDelayedExpansion

rem Run the download from a temporary copy because this file may be replaced.
if /I "%~1"=="--download-worker" goto :worker
chcp 65001 >nul
echo.
echo This will download GitHub main and replace local tracked files.
choice /C YN /N /M "Continue with download? (Y/N): "
if errorlevel 2 (
    echo Download cancelled. No files were changed.
    pause
    exit /b 0
)
set "WORKER=%TEMP%\git-download-%RANDOM%-%RANDOM%.bat"
copy /y "%~f0" "%WORKER%" >nul
if errorlevel 1 exit /b 1
(
    call "%WORKER%" --download-worker "%~dp0."
    set "DOWNLOAD_EXIT=!ERRORLEVEL!"
    del /q "%WORKER%" >nul 2>&1
    exit /b !DOWNLOAD_EXIT!
)

:worker
setlocal DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~2" || goto :failed
set "PROJECT_ROOT=%CD%"

where git >nul 2>&1
if errorlevel 1 goto :git_missing
set "REPO_ROOT="
for /f "delims=" %%G in ('git rev-parse --show-toplevel 2^>nul') do set "REPO_ROOT=%%G"
if not defined REPO_ROOT goto :not_repository
for %%G in ("%REPO_ROOT%") do set "REPO_ROOT=%%~fG"
if /I not "%PROJECT_ROOT%"=="%REPO_ROOT%" goto :wrong_root
git remote get-url origin >nul 2>&1
if errorlevel 1 goto :no_origin

set "CURRENT_BRANCH="
for /f "delims=" %%B in ('git symbolic-ref --quiet --short HEAD 2^>nul') do set "CURRENT_BRANCH=%%B"
if /I not "%CURRENT_BRANCH%"=="main" goto :wrong_branch

rem Do not overwrite files while another Git operation is unfinished.
for %%S in (MERGE_HEAD rebase-merge rebase-apply CHERRY_PICK_HEAD REVERT_HEAD sequencer) do (
    for /f "delims=" %%G in ('git rev-parse --git-path %%S') do if exist "%%G" goto :operation_active
)
git ls-files --stage | findstr /B /C:"160000 " >nul
if not errorlevel 1 goto :submodules

echo [1/4] Fetching GitHub main...
git fetch --no-tags origin +refs/heads/main:refs/remotes/origin/main
if errorlevel 1 goto :failed
set "TARGET_COMMIT="
for /f "delims=" %%G in ('git rev-parse --verify refs/remotes/origin/main') do set "TARGET_COMMIT=%%G"
if not defined TARGET_COMMIT goto :failed
git ls-tree -r "%TARGET_COMMIT%" | findstr /B /C:"160000 " >nul
if not errorlevel 1 goto :submodules

set "LOCAL_CHANGES="
for /f "delims=" %%L in ('git status --porcelain=v1') do set "LOCAL_CHANGES=1"
set "LOCAL_COMMITS=0"
for /f "delims=" %%C in ('git rev-list --count refs/remotes/origin/main..HEAD') do set "LOCAL_COMMITS=%%C"
if not defined LOCAL_CHANGES if "%LOCAL_COMMITS%"=="0" goto :replace

set "BACKUP_ID="
for /f "delims=" %%T in ('powershell.exe -NoProfile -Command "Get-Date -Format yyyyMMdd-HHmmss-fff"') do set "BACKUP_ID=%%T"
if not defined BACKUP_ID goto :failed
for %%G in ("%PROJECT_ROOT%") do set "PROJECT_NAME=%%~nxG"
set "BACKUP_DIR=%PROJECT_ROOT%\..\_git_download_backups\%PROJECT_NAME%\%BACKUP_ID%-%RANDOM%"
if exist "%BACKUP_DIR%" goto :failed
mkdir "%BACKUP_DIR%\files"
if errorlevel 1 goto :failed

echo [2/4] Backing up local work before overwrite...
echo Backup: "%BACKUP_DIR%"
rem Re-creatable dependency and build caches are excluded from the file backup.
robocopy "%PROJECT_ROOT%" "%BACKUP_DIR%\files" /E /COPY:DAT /DCOPY:DAT /XJ /SL /R:1 /W:1 /XD "%PROJECT_ROOT%\.git" "%PROJECT_ROOT%\node_modules" "%PROJECT_ROOT%\dist" "%PROJECT_ROOT%\.venv" "%PROJECT_ROOT%\venv" "%PROJECT_ROOT%\__pycache__" "%PROJECT_ROOT%\.cache" /XF "%PROJECT_ROOT%\.git" /NP /NFL /NDL /LOG:"%BACKUP_DIR%\copy.log"
if errorlevel 8 goto :backup_failed

echo [3/4] Backing up local Git history...
git bundle create "%BACKUP_DIR%\history.bundle" --all
if errorlevel 1 goto :backup_failed
git bundle verify "%BACKUP_DIR%\history.bundle"
if errorlevel 1 goto :backup_failed
git status --porcelain=v1 > "%BACKUP_DIR%\status-before.txt"
if errorlevel 1 goto :backup_failed
git rev-parse HEAD > "%BACKUP_DIR%\head-before.txt"
if errorlevel 1 goto :backup_failed
> "%BACKUP_DIR%\RESTORE.txt" echo Local files before overwrite are in the files folder.
>> "%BACKUP_DIR%\RESTORE.txt" echo Local Git history before overwrite is in history.bundle.
>> "%BACKUP_DIR%\RESTORE.txt" echo Dependency and build caches were intentionally excluded from the file backup.

:replace
if not defined BACKUP_DIR echo [2/4] No local work needs backup.
if not defined BACKUP_DIR echo [3/4] Local Git history already matches GitHub.
echo [4/4] Replacing tracked files with GitHub main...
git reset --hard "%TARGET_COMMIT%"
if errorlevel 1 goto :failed
git diff --quiet "%TARGET_COMMIT%" --
if errorlevel 1 goto :failed

echo.
echo Download completed. Tracked files now match GitHub main.
echo Untracked files are retained unless Git needed to replace an obstructing path.
if defined BACKUP_DIR echo Backup: "%BACKUP_DIR%"
pause
exit /b 0

:wrong_root
echo [ERROR] Put this script in the project repository root.
goto :failed
:wrong_branch
echo [ERROR] Switch to main before downloading.
goto :failed
:operation_active
echo [ERROR] Finish or abort the existing Git operation before downloading.
goto :failed
:submodules
echo [ERROR] This helper does not overwrite repositories containing submodules.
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
:backup_failed
echo [ERROR] Backup failed. Local files have NOT been reset.
goto :failed
:failed
echo [ERROR] Download stopped. Review the error above.
if defined BACKUP_DIR echo Backup location, if created: "%BACKUP_DIR%"
pause
exit /b 1
