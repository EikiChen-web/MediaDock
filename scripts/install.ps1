$ErrorActionPreference = "Stop"
$ProjectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$RuntimePython = Join-Path $ProjectRoot ".runtime\python\python.exe"
$VirtualEnvironment = Join-Path $ProjectRoot ".venv"
$PreviousEnvironment = Join-Path $ProjectRoot ".venv.pre-reinstall"

& (Join-Path $PSScriptRoot "dev_shell.ps1") -Quiet

if (-not (Test-Path -LiteralPath $RuntimePython -PathType Leaf)) {
    throw "Project-local Python was not found: $RuntimePython"
}

& $RuntimePython -c "import struct, sys; raise SystemExit(0 if sys.version_info[:2] == (3, 12) and struct.calcsize('P') == 8 else 1)"
if ($LASTEXITCODE -ne 0) {
    throw "The project runtime must be 64-bit CPython 3.12."
}

if (Test-Path -LiteralPath $VirtualEnvironment) {
    if (Test-Path -LiteralPath $PreviousEnvironment) {
        throw "Both .venv and .venv.pre-reinstall exist; refusing to overwrite either environment."
    }
    $ResolvedSource = [IO.Path]::GetFullPath($VirtualEnvironment)
    $ResolvedTarget = [IO.Path]::GetFullPath($PreviousEnvironment)
    if (-not $ResolvedSource.StartsWith($ProjectRoot, [StringComparison]::OrdinalIgnoreCase) -or
        -not $ResolvedTarget.StartsWith($ProjectRoot, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Virtual-environment move escaped the MediaDock project root."
    }
    Move-Item -LiteralPath $ResolvedSource -Destination $ResolvedTarget
}

Push-Location $ProjectRoot
try {
    & $RuntimePython -m venv $VirtualEnvironment
    if ($LASTEXITCODE -ne 0) { throw "Virtual environment creation failed." }
    $Python = Join-Path $VirtualEnvironment "Scripts\python.exe"
    $Configuration = Get-Content -LiteralPath (Join-Path $VirtualEnvironment "pyvenv.cfg") -Raw
    foreach ($Forbidden in "CArthur23", ".codex-runtimes", "D:\AI\Codex\Cache", "WindowsApps") {
        if ($Configuration.IndexOf($Forbidden, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
            throw "New pyvenv.cfg contains a forbidden external runtime path: $Forbidden"
        }
    }
    & $Python -m pip install --upgrade pip setuptools wheel --cache-dir $env:PIP_CACHE_DIR
    if ($LASTEXITCODE -ne 0) { throw "Local pip/bootstrap package installation failed." }
    & $Python -m pip install -r requirements-dev.txt --cache-dir $env:PIP_CACHE_DIR
    if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }
    & $Python -m pip install -e . --cache-dir $env:PIP_CACHE_DIR
    if ($LASTEXITCODE -ne 0) { throw "Editable package installation failed." }
    Write-Host "MediaDock project-local Python environment is ready: $Python" -ForegroundColor Green
} finally {
    Pop-Location
}
