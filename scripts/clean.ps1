param(
    [switch]$IncludeExecutable
)

$ErrorActionPreference = "Stop"
$ProjectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$RootPrefix = $ProjectRoot.TrimEnd("\") + "\"

function Remove-WorkspaceItem([string]$Target) {
    $Resolved = [IO.Path]::GetFullPath($Target)
    if (-not $Resolved.StartsWith($RootPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to remove a path outside the workspace: $Resolved"
    }
    if (Test-Path -LiteralPath $Resolved) {
        Remove-Item -LiteralPath $Resolved -Recurse -Force
        Write-Host "Removed $Resolved"
    }
}

Remove-WorkspaceItem (Join-Path $ProjectRoot "build")
Get-ChildItem -LiteralPath $ProjectRoot -Directory -Filter "*.build" | ForEach-Object {
    Remove-WorkspaceItem $_.FullName
}
Get-ChildItem -LiteralPath $ProjectRoot -Directory -Filter "*.dist" | ForEach-Object {
    Remove-WorkspaceItem $_.FullName
}
Get-ChildItem -LiteralPath $ProjectRoot -Directory -Filter "*.onefile-build" | ForEach-Object {
    Remove-WorkspaceItem $_.FullName
}
if ($IncludeExecutable) {
    Remove-WorkspaceItem (Join-Path $ProjectRoot "dist")
}
