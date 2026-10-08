@echo off
setlocal
chcp 65001 >nul
set "TPMS_SETUP_FILE=%~f0"
set "PYTHONUTF8=1"
set "PIP_CONFIG_FILE=nul"
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -Command "$text = [IO.File]::ReadAllText($env:TPMS_SETUP_FILE); & ([scriptblock]::Create(($text -split '(?m)^# POWERSHELL_START\r?$', 2)[1]))"
set "SETUP_RESULT=%errorlevel%"
pause
exit /b %SETUP_RESULT%
# POWERSHELL_START
$ErrorActionPreference = 'Stop'
$root = Split-Path -LiteralPath $env:TPMS_SETUP_FILE
Set-Location -LiteralPath $root
$venv = Join-Path $root '.venv'
$venvPython = Join-Path $venv 'Scripts\python.exe'
$stage = 'Python 3.12 detection'

function Test-Python312([string] $exe) {
    if (-not $exe -or -not (Test-Path -LiteralPath $exe -PathType Leaf)) { return $false }
    try {
        & $exe -I -c "import sys, struct, pathlib, venv, ensurepip; sys.exit(0 if sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 and sys.prefix == sys.base_prefix and not (pathlib.Path(sys.prefix)/'conda-meta').exists() else 1)" *> $null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

function Find-Python312 {
    # The launcher, registry and absolute paths also work before PATH refresh.
    $candidates = @()
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        try {
            $found = & $launcher.Source -3.12 -I -c 'import sys; print(sys.executable)' 2>$null
            if ($LASTEXITCODE -eq 0) { $candidates += $found }
        } catch { } # Missing runtimes may produce a native stderr error in PowerShell 5.1.
    }
    foreach ($hive in @('HKCU:\Software\Python\PythonCore', 'HKLM:\Software\Python\PythonCore', 'HKLM:\Software\WOW6432Node\Python\PythonCore')) {
        foreach ($key in @(Get-ChildItem -LiteralPath $hive -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -like '3.12*' })) {
            $install = Get-Item -LiteralPath ($key.PSPath + '\InstallPath') -ErrorAction SilentlyContinue
            if ($install) {
                $candidates += $install.GetValue('ExecutablePath')
                $directory = $install.GetValue('')
                if ($directory) { $candidates += Join-Path $directory 'python.exe' }
            }
        }
    }
    foreach ($directory in @("$env:LOCALAPPDATA\Programs\Python\Python312", "$env:ProgramFiles\Python312", "${env:ProgramFiles(x86)}\Python312")) {
        $candidates += Join-Path $directory 'python.exe'
    }
    foreach ($candidate in ($candidates | Where-Object { $_ } | Select-Object -Unique)) {
        if (Test-Python312 $candidate) { return [string] $candidate }
    }
    return $null
}

function Test-Venv {
    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf) -or -not (Test-Path -LiteralPath (Join-Path $venv 'Scripts\pythonw.exe') -PathType Leaf)) { return $false }
    try {
        & $venvPython -I -c "import sys, pathlib, pip, encodings, struct; p=pathlib.Path(sys.argv[1]).resolve(); c=(p/'pyvenv.cfg').read_text(encoding='utf-8').lower(); sys.exit(0 if sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 and pathlib.Path(sys.prefix).resolve() == p and sys.prefix != sys.base_prefix and 'include-system-site-packages = false' in c else 1)" $venv *> $null
        if ($LASTEXITCODE -ne 0) { return $false }
        & $venvPython -I -m pip --isolated --version *> $null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

try {
    $python = Find-Python312
    if (-not $python) {
        $stage = 'Python 3.12 installation'
        Write-Host '[INFO] Runnable 64-bit Python 3.12 was not found. Installing for the current user...'
        $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
        if ($winget) {
            # Override winget's PrependPath=1 default; leave PATH, launcher and associations alone.
            & $winget.Source install --id Python.Python.3.12 --exact --source winget --scope user --architecture x64 --silent --override '/quiet InstallAllUsers=0 PrependPath=0 Include_launcher=0 AssociateFiles=0' --accept-package-agreements --accept-source-agreements --disable-interactivity
            $installResult = $LASTEXITCODE
            if ($installResult -ne 0) { Write-Host "[WARN] winget exit code: $installResult" }
            $python = Find-Python312
        }
        if (-not $python) {
            throw 'Automatic installation is unavailable or Python cannot run. Install Python 3.12 (Windows installer, 64-bit) for the current user from https://www.python.org/downloads/release/python-31210/ , then run setup_studio.bat again. If already installed, use its installer Repair option. winget is provided by Microsoft App Installer.'
        }
    }
    Write-Host "[INFO] Python 3.12: $python"
    $stage = 'virtual environment creation / repair'
    if (-not (Test-Venv)) {
        # Never clear a linked directory or a path outside this project.
        if (Test-Path -LiteralPath $venv) {
            $item = Get-Item -LiteralPath $venv -Force
            if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw '.venv is a file or linked directory. Move it aside manually, then rerun setup.'
            }
            if (Get-ChildItem -LiteralPath $venv -Recurse -Force -ErrorAction Stop | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint } | Select-Object -First 1) {
                throw '.venv contains a linked path. Move it aside manually, then rerun setup.'
            }
            Write-Host '[INFO] Repairing .venv with Python 3.12...'
            & $python -I -m venv --clear $venv
        } else {
            Write-Host '[INFO] Creating .venv with Python 3.12...'
            & $python -I -m venv $venv
        }
        if ($LASTEXITCODE -ne 0 -or -not (Test-Venv)) { throw 'Could not create a working .venv. Close TPMS Studio and Python processes using it; check folder write permissions and free disk space, then rerun setup.' }
    } else {
        Write-Host '[INFO] Existing Python 3.12 virtual environment is healthy.'
    }
    $stage = 'dependency check / installation'
    $check = @'
import sys
from importlib.metadata import version, PackageNotFoundError
from pip._internal.req.req_file import parse_requirements
from pip._internal.network.session import PipSession
from pip._vendor.packaging.requirements import Requirement
missing = []
with PipSession() as session:
    for entry in parse_requirements("requirements-desktop.txt", session=session):
        req = Requirement(entry.requirement)
        if req.marker and not req.marker.evaluate():
            continue
        try:
            installed = version(req.name)
        except PackageNotFoundError:
            installed = None
        if installed is None or not req.specifier.contains(installed, prereleases=True):
            missing.append(str(req))
if missing:
    print("[INFO] Missing or incompatible: " + ", ".join(missing))
    sys.exit(10)
print("[INFO] All declared package versions satisfy the project requirements.")
'@
    $check | & $venvPython -I -
    $checkResult = $LASTEXITCODE
    if ($checkResult -notin @(0, 10)) { throw 'Cannot read package requirements or metadata. Check the requirements files and the error above; move a damaged .venv aside and rerun setup.' }
    $needsInstall = ($checkResult -eq 10)
    if (-not $needsInstall) {
        & $venvPython -I -m pip --isolated check
        $needsInstall = ($LASTEXITCODE -ne 0)
    }
    if ($needsInstall) {
        # Without --upgrade, pip retains already-satisfied packages.
        & $venvPython -I -m pip --isolated install --no-user --disable-pip-version-check -r requirements-desktop.txt
        if ($LASTEXITCODE -ne 0) { throw 'Package installation failed. Check the pip error above: verify internet/proxy access, free disk space, and requirements compatibility. For a Windows long-path error, move the project to a shorter folder path. Close Studio if files are locked, then rerun setup.' }
        $check | & $venvPython -I -
        if ($LASTEXITCODE -ne 0) { throw 'Installed versions do not satisfy requirements. Check the package errors above and rerun setup.' }
        & $venvPython -I -m pip --isolated check
        if ($LASTEXITCODE -ne 0) { throw 'Package dependency conflicts remain. Check the named packages above; move .venv aside and rerun setup to rebuild it using project requirements.' }
    } else {
        Write-Host '[INFO] Dependencies are healthy. Skipping installation.'
    }
    $stage = 'desktop dependency startup check'
    & $venvPython -I -c 'import PySide6, open3d, shapely, triangle, rtree'
    if ($LASTEXITCODE -ne 0) { throw 'Desktop dependency import failed. Check the traceback above. For missing DLLs, install/repair the Microsoft Visual C++ 2015-2022 x64 Redistributable (https://aka.ms/vs/17/release/vc_redist.x64.exe). For damaged packages, move .venv aside and rerun setup.' }
    Write-Host 'TPMS Studio is ready. Double-click TPMS_Studio.bat.'
    exit 0
} catch {
    Write-Host "[ERROR] $stage failed: $($_.Exception.Message)"
    Write-Host '[INFO] Setup did not finish. Resolve the error above and run setup_studio.bat again.'
    exit 1
}
