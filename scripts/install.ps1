param(
    [string]$PythonPath = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))

if (-not $PythonPath) {
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($launcher) {
        $PythonPath = $launcher.Source
        $pythonArguments = $null
        foreach ($selector in "-3", "-3.14", "-3.13", "-3.12", "-3.11") {
            & $PythonPath $selector -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
            if ($LASTEXITCODE -eq 0) {
                $pythonArguments = @($selector)
                break
            }
        }
        if ($null -eq $pythonArguments) {
            throw "Python 3.11+ was not found through the py launcher."
        }
    } else {
        $python = Get-Command python -ErrorAction SilentlyContinue
        if (-not $python) {
            throw "Python 3.11+ was not found. Install Python or pass -PythonPath."
        }
        $PythonPath = $python.Source
        $pythonArguments = @()
    }
} else {
    $pythonArguments = @()
}

& $PythonPath @pythonArguments -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
if ($LASTEXITCODE -ne 0) {
    throw "The selected interpreter must be Python 3.11 or newer."
}

Push-Location $ProjectRoot
try {
    & $PythonPath @pythonArguments -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Virtual environment creation failed." }
    & ".\.venv\Scripts\python.exe" -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed." }
    & ".\.venv\Scripts\python.exe" -m pip install -r requirements-dev.txt
    if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }
    & ".\.venv\Scripts\python.exe" -m pip install -e .
    if ($LASTEXITCODE -ne 0) { throw "Editable package installation failed." }
    Write-Host "MediaDock development environment is ready." -ForegroundColor Green
} finally {
    Pop-Location
}
