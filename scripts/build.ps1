param(
    [switch]$Standalone,
    [switch]$Console
)

$ErrorActionPreference = "Stop"
$ProjectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
& (Join-Path $PSScriptRoot "dev_shell.ps1") -Quiet
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Virtual environment not found. Run scripts\install.ps1 first."
}

$SourceRoot = Join-Path $ProjectRoot "src"
$VersionSource = Get-Content -LiteralPath (Join-Path $SourceRoot "mediadock\version.py") -Raw
$VersionMatch = [regex]::Match($VersionSource, '(?m)^WINDOWS_VERSION = "(\d+\.\d+\.\d+\.\d+)"\r?$')
if (-not $VersionMatch.Success) { throw "Windows release version is missing." }
$WindowsVersion = $VersionMatch.Groups[1].Value
$Main = Join-Path $SourceRoot "mediadock\main.py"
$Qml = Join-Path $SourceRoot "mediadock\qml"
$Resources = Join-Path $SourceRoot "mediadock\resources"
$Icon = Join-Path $Resources "icons\mediadock.ico"
$DistRoot = Join-Path $ProjectRoot "dist"
$Output = Join-Path $DistRoot "isolated"
$NuitkaCache = Join-Path $ProjectRoot ".cache\nuitka"
if (-not (Test-Path -LiteralPath $Icon -PathType Leaf)) {
    throw "Tracked application icon is missing: $Icon"
}
New-Item -ItemType Directory -Force -Path $NuitkaCache | Out-Null

$SavedEnvironment = @{
    PYTHONPATH = [Environment]::GetEnvironmentVariable("PYTHONPATH", "Process")
    NUITKA_CACHE_DIR = [Environment]::GetEnvironmentVariable("NUITKA_CACHE_DIR", "Process")
}
try {
    $env:PYTHONPATH = $SourceRoot
    $env:NUITKA_CACHE_DIR = $NuitkaCache
    $WorkRoot = Join-Path $NuitkaCache "work"
    $BuildOutput = Join-Path $WorkRoot ([Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $BuildOutput | Out-Null

$Mode = if ($Standalone) { "standalone" } else { "onefile" }
$ConsoleMode = if ($Console) { "force" } else { "disable" }
$OutputFilename = if ($Console) { "MediaDock-Diagnostic.exe" } else { "MediaDock.exe" }
$Arguments = @(
    "-m", "nuitka",
    "--mode=$Mode",
    "--assume-yes-for-downloads",
    "--mingw64",
    "--enable-plugin=pyside6",
    "--include-qt-plugins=qml",
    "--windows-console-mode=$ConsoleMode",
    "--windows-icon-from-ico=$Icon",
    "--company-name=MediaDock",
    "--product-name=MediaDock",
    "--file-description=MediaDock video downloader",
    "--file-version=$WindowsVersion",
    "--product-version=$WindowsVersion",
    "--output-dir=$BuildOutput",
    "--output-filename=$OutputFilename",
    "--include-data-dir=$Qml=mediadock/qml",
    "--include-data-dir=$Resources=mediadock/resources",
    "--nofollow-import-to=pytest,coverage",
    "--remove-output"
)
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

$Built = if ($Standalone) {
    Join-Path $BuildOutput "main.dist\$OutputFilename"
} else {
    Join-Path $BuildOutput $OutputFilename
}
    if (-not (Test-Path -LiteralPath $Built -PathType Leaf)) {
        throw "Build completed but the executable was not found: $Built"
    }

    $PublishId = [Guid]::NewGuid().ToString("N")
    $PublishStage = Join-Path $DistRoot (".isolated-publish-" + $PublishId)
    New-Item -ItemType Directory -Force -Path $DistRoot | Out-Null
    New-Item -ItemType Directory -Path $PublishStage | Out-Null

    if ($Standalone) {
        $StagedDirectory = Join-Path $PublishStage "main.dist"
        Copy-Item -LiteralPath (Split-Path -Parent $Built) -Destination $StagedDirectory -Recurse
        $StagedExpected = Join-Path $StagedDirectory $OutputFilename
    } else {
        $StagedExpected = Join-Path $PublishStage $OutputFilename
        Copy-Item -LiteralPath $Built -Destination $StagedExpected
    }
    if (-not (Test-Path -LiteralPath $StagedExpected -PathType Leaf)) {
        throw "Build completed but the staged executable was not found: $StagedExpected"
    }

    $PreviousOutput = $null
    if (Test-Path -LiteralPath $Output) {
        $PreviousOutput = Join-Path $DistRoot ("isolated.pre-publish-" + $PublishId)
        Move-Item -LiteralPath $Output -Destination $PreviousOutput
    }
    try {
        Move-Item -LiteralPath $PublishStage -Destination $Output
    } catch {
        if ($PreviousOutput -and
            -not (Test-Path -LiteralPath $Output) -and
            (Test-Path -LiteralPath $PreviousOutput)) {
            Move-Item -LiteralPath $PreviousOutput -Destination $Output
        }
        throw
    }

    $Expected = if ($Standalone) {
        Join-Path $Output "main.dist\$OutputFilename"
    } else {
        Join-Path $Output $OutputFilename
    }
    if (-not (Test-Path -LiteralPath $Expected -PathType Leaf)) {
        throw "Build completed but the published executable was not found: $Expected"
    }
    Write-Host "Built $Expected" -ForegroundColor Green
} finally {
    foreach ($Name in $SavedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($Name, $SavedEnvironment[$Name], "Process")
    }
}
