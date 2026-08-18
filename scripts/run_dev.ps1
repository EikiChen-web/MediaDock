param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ApplicationArguments
)

$ErrorActionPreference = "Stop"
$ProjectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
& (Join-Path $PSScriptRoot "dev_shell.ps1") -Quiet
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Virtual environment not found. Run scripts\install.ps1 first."
}

Push-Location $ProjectRoot
try {
    & $Python -m mediadock @ApplicationArguments
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
