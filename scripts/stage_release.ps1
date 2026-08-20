param(
    [Parameter(Mandatory = $true)]
    [string]$Executable,
    [string]$ReleaseDirectory = "",
    [string]$ToolRoot = "",
    [string]$SourceManifest = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Project virtual environment was not found: $Python"
}

if (-not $ReleaseDirectory) {
    $ReleaseDirectory = Join-Path $ProjectRoot "dist\release\MediaDock"
}
if (-not $ToolRoot) {
    $ToolRoot = Join-Path $ProjectRoot "tools"
}
if (-not $SourceManifest) {
    $SourceManifest = Join-Path $ToolRoot "manifest.json"
}

$Arguments = @(
    "-m", "mediadock.release_staging",
    "--executable", [IO.Path]::GetFullPath($Executable),
    "--tool-root", [IO.Path]::GetFullPath($ToolRoot),
    "--source-manifest", [IO.Path]::GetFullPath($SourceManifest),
    "--release-dir", [IO.Path]::GetFullPath($ReleaseDirectory)
)

Push-Location $ProjectRoot
try {
    & $Python @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Release staging failed with exit code $LASTEXITCODE."
    }
} finally {
    Pop-Location
}
