param(
    [switch]$Quiet
)

$ErrorActionPreference = "Stop"
$ProjectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$CacheRoot = Join-Path $ProjectRoot ".cache"
$DataRoot = Join-Path $ProjectRoot ".data"

$Directories = @(
    $DataRoot,
    (Join-Path $DataRoot "archives"),
    (Join-Path $DataRoot "cache"),
    (Join-Path $DataRoot "downloads"),
    (Join-Path $CacheRoot "pip"),
    (Join-Path $CacheRoot "pycache"),
    (Join-Path $CacheRoot "nuitka"),
    (Join-Path $CacheRoot "pytest"),
    (Join-Path $CacheRoot "tmp"),
    (Join-Path $CacheRoot "deno"),
    (Join-Path $ProjectRoot "tools\yt-dlp"),
    (Join-Path $ProjectRoot "tools\ffmpeg"),
    (Join-Path $ProjectRoot "tools\deno")
)
foreach ($Directory in $Directories) {
    New-Item -ItemType Directory -Force -Path $Directory | Out-Null
}

# Every assignment is process-scoped. No registry, machine environment, user
# environment or persistent PATH entry is touched.
$env:MEDIADOCK_PROJECT_ROOT = $ProjectRoot
$env:MEDIADOCK_DATA_DIR = $DataRoot
$env:PIP_CACHE_DIR = Join-Path $CacheRoot "pip"
$env:PYTHONPYCACHEPREFIX = Join-Path $CacheRoot "pycache"
$env:NUITKA_CACHE_DIR = Join-Path $CacheRoot "nuitka"
$env:TEMP = Join-Path $CacheRoot "tmp"
$env:TMP = Join-Path $CacheRoot "tmp"
$env:DENO_DIR = Join-Path $CacheRoot "deno"
$env:PYTHONNOUSERSITE = "1"
$env:PYTHONPATH = Join-Path $ProjectRoot "src"
$env:PIP_REQUIRE_VIRTUALENV = "1"
$env:PIP_DISABLE_PIP_VERSION_CHECK = "1"

$PathPrefixes = @(
    (Join-Path $ProjectRoot ".venv\Scripts"),
    (Join-Path $ProjectRoot "tools\yt-dlp"),
    (Join-Path $ProjectRoot "tools\ffmpeg"),
    (Join-Path $ProjectRoot "tools\deno")
)
$Seen = [Collections.Generic.HashSet[string]]::new(
    [StringComparer]::OrdinalIgnoreCase
)
$PathEntries = [Collections.Generic.List[string]]::new()
foreach ($Entry in @($PathPrefixes + @($env:PATH -split ";"))) {
    $Value = [string]$Entry
    if ($Value -and $Seen.Add($Value)) {
        $PathEntries.Add($Value)
    }
}
$env:PATH = [string]::Join(";", $PathEntries)

if (-not $Quiet) {
    Write-Host "MediaDock isolated development environment (process only)" -ForegroundColor Green
    $DisplayedEnvironment = [ordered]@{
        MEDIADOCK_PROJECT_ROOT = $env:MEDIADOCK_PROJECT_ROOT
        MEDIADOCK_DATA_DIR = $env:MEDIADOCK_DATA_DIR
        PIP_CACHE_DIR = $env:PIP_CACHE_DIR
        PYTHONPYCACHEPREFIX = $env:PYTHONPYCACHEPREFIX
        NUITKA_CACHE_DIR = $env:NUITKA_CACHE_DIR
        TEMP = $env:TEMP
        TMP = $env:TMP
        DENO_DIR = $env:DENO_DIR
        PYTHONPATH = $env:PYTHONPATH
    }
    foreach ($Item in $DisplayedEnvironment.GetEnumerator()) {
        Write-Host ("{0}={1}" -f $Item.Key, [IO.Path]::GetFullPath($Item.Value))
    }
    foreach ($CommandName in "python", "yt-dlp", "ffmpeg", "ffprobe", "deno") {
        $Command = Get-Command $CommandName -CommandType Application -ErrorAction SilentlyContinue
        $Resolved = if ($Command) { [IO.Path]::GetFullPath($Command.Source) } else { "<not found>" }
        Write-Host ("{0}={1}" -f $CommandName, $Resolved)
    }
    Write-Host "PATH prefix (process only):"
    foreach ($Entry in $PathPrefixes) {
        Write-Host ("  " + [IO.Path]::GetFullPath($Entry))
    }
}
