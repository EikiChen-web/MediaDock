param(
    [switch]$Quiet,
    [switch]$DefineOnly
)

$ErrorActionPreference = "Stop"

function Test-MediaDockExpectedCommand {
    param(
        [Parameter(Mandatory)]
        [string]$CommandName,
        [Parameter(Mandatory)]
        [string]$ExpectedPath,
        [scriptblock]$CommandResolver
    )

    $ExpectedAbsolutePath = [IO.Path]::GetFullPath($ExpectedPath)
    if (-not (Test-Path -LiteralPath $ExpectedAbsolutePath -PathType Leaf)) {
        throw "Expected project-local executable is missing for $CommandName`: $ExpectedAbsolutePath"
    }

    $Command = if ($null -ne $CommandResolver) {
        & $CommandResolver $CommandName | Select-Object -First 1
    } else {
        Get-Command $CommandName -CommandType Application -ErrorAction SilentlyContinue |
            Select-Object -First 1
    }
    if ($null -eq $Command) {
        throw "PATH resolution did not find an application for $CommandName; expected $ExpectedAbsolutePath"
    }

    $ResolvedAbsolutePath = [IO.Path]::GetFullPath([string]$Command.Path)
    if (-not [StringComparer]::OrdinalIgnoreCase.Equals(
            $ResolvedAbsolutePath,
            $ExpectedAbsolutePath
        )) {
        throw "PATH resolution mismatch for $CommandName`: expected $ExpectedAbsolutePath; first result was $ResolvedAbsolutePath"
    }

    return $ResolvedAbsolutePath
}

if ($DefineOnly) {
    return
}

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

$ExpectedCommands = [ordered]@{
    python  = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
    "yt-dlp" = Join-Path $ProjectRoot "tools\yt-dlp\yt-dlp.exe"
    ffmpeg  = Join-Path $ProjectRoot "tools\ffmpeg\ffmpeg.exe"
    ffprobe = Join-Path $ProjectRoot "tools\ffmpeg\ffprobe.exe"
    deno    = Join-Path $ProjectRoot "tools\deno\deno.exe"
}
foreach ($ExpectedCommand in $ExpectedCommands.GetEnumerator()) {
    $Resolved = Test-MediaDockExpectedCommand `
        -CommandName $ExpectedCommand.Key `
        -ExpectedPath $ExpectedCommand.Value
    if (-not $Quiet) {
        Write-Host ("{0}={1}" -f $ExpectedCommand.Key, $Resolved)
    }
}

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
    Write-Host "PATH prefix (process only):"
    foreach ($Entry in $PathPrefixes) {
        Write-Host ("  " + [IO.Path]::GetFullPath($Entry))
    }
}
