param(
    [switch]$Standalone,
    [switch]$Console
)

$ErrorActionPreference = "Stop"
$ProjectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Virtual environment not found. Run scripts\install.ps1 first."
}

$SourceRoot = Join-Path $ProjectRoot "src"
$Main = Join-Path $SourceRoot "mediadock\main.py"
$Qml = Join-Path $SourceRoot "mediadock\qml"
$Resources = Join-Path $SourceRoot "mediadock\resources"
$Icon = Join-Path $Resources "icons\mediadock.ico"
$Output = Join-Path $ProjectRoot "dist"
New-Item -ItemType Directory -Force -Path $Output | Out-Null

$SavedEnvironment = @{
    PYTHONPATH = [Environment]::GetEnvironmentVariable("PYTHONPATH", "Process")
    NUITKA_CACHE_DIR = [Environment]::GetEnvironmentVariable("NUITKA_CACHE_DIR", "Process")
}
try {
    $env:PYTHONPATH = $SourceRoot
    $env:NUITKA_CACHE_DIR = Join-Path $ProjectRoot ".nuitka-cache"
    & $Python (Join-Path $PSScriptRoot "generate_icon.py")
    if ($LASTEXITCODE -ne 0) { throw "Application icon generation failed." }

$Mode = if ($Standalone) { "standalone" } else { "onefile" }
$ConsoleMode = if ($Console) { "force" } else { "disable" }
$OutputFilename = if ($Console) { "MediaDock-Diagnostic.exe" } else { "MediaDock.exe" }
$PythonBase = (& $Python -c "import sys; print(sys.base_prefix)").Trim()
$RuntimeDlls = @()
$StableAbiDll = Join-Path $PythonBase "python3.dll"
if (Test-Path -LiteralPath $StableAbiDll -PathType Leaf) {
    $RuntimeDlls += Get-Item -LiteralPath $StableAbiDll
}
$PythonDllDirectory = Join-Path $PythonBase "DLLs"
if (Test-Path -LiteralPath $PythonDllDirectory -PathType Container) {
    foreach ($Pattern in "sqlite3.dll", "libffi*.dll", "libcrypto*.dll", "libssl*.dll") {
        $RuntimeDlls += Get-ChildItem -File -LiteralPath $PythonDllDirectory -Filter $Pattern
    }
}
$Arguments = @(
    "-m", "nuitka",
    "--mode=$Mode",
    "--assume-yes-for-downloads",
    "--enable-plugin=pyside6",
    "--include-qt-plugins=qml",
    "--windows-console-mode=$ConsoleMode",
    "--windows-icon-from-ico=$Icon",
    "--company-name=MediaDock",
    "--product-name=MediaDock",
    "--file-description=MediaDock video downloader",
    "--file-version=0.1.0.0",
    "--product-version=0.1.0.0",
    "--output-dir=$Output",
    "--output-filename=$OutputFilename",
    "--include-data-dir=$Qml=mediadock/qml",
    "--include-data-dir=$Resources=mediadock/resources",
    "--nofollow-import-to=pytest,coverage",
    "--remove-output"
)
foreach ($RuntimeDll in $RuntimeDlls) {
    $Arguments += "--include-data-files=$($RuntimeDll.FullName)=$($RuntimeDll.Name)"
}
$Arguments += $Main

Push-Location $ProjectRoot
try {
    & $Python @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Nuitka build failed with exit code $LASTEXITCODE."
    }
} finally {
    Pop-Location
}

$Expected = if ($Standalone) {
    Join-Path $Output "main.dist\$OutputFilename"
} else {
    Join-Path $Output $OutputFilename
}
    if (-not (Test-Path -LiteralPath $Expected -PathType Leaf)) {
        throw "Build completed but the executable was not found: $Expected"
    }
    Write-Host "Built $Expected" -ForegroundColor Green
} finally {
    foreach ($Name in $SavedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($Name, $SavedEnvironment[$Name], "Process")
    }
}
