param(
    [Parameter(Mandatory)][string]$Entry,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{64}$')][string]$EntrySHA256,
    [switch]$CheckOnly,
    [switch]$SmokeTest
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Assert-Hash([string]$Path, [string]$Expected) {
    if ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() -cne $Expected) {
        throw "SHA256 mismatch: $Path"
    }
}
function Assert-NoLink([string]$Path) {
    $cursor = [IO.Path]::GetFullPath($Path)
    while ($cursor) {
        if (Test-Path -LiteralPath $cursor) {
            if ((Get-Item -LiteralPath $cursor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Reparse path refused: $cursor"
            }
        }
        $parent = [IO.Directory]::GetParent($cursor)
        $cursor = if ($null -eq $parent) { $null } else { $parent.FullName }
    }
}
Assert-NoLink $Entry
Assert-Hash $Entry $EntrySHA256
$config = Get-Content -LiteralPath $Entry -Raw -Encoding UTF8 | ConvertFrom-Json
$rc = if ($config.PSObject.Properties.Name -contains 'rc') { [string]$config.rc } else { 'RC4' }
if ($rc -cnotin @('RC4', 'RC5', 'RC6', 'RC7', 'RC8') -or $config.schema -ne 1 -or $config.version -cne '0.3.0-beta2' -or $config.ipc -ne 3) { throw 'Invalid real-task entry' }
Assert-Hash $PSCommandPath $config.script_sha256
Assert-NoLink $config.binding
Assert-Hash $config.binding $config.binding_sha256
$binding = Get-Content -LiteralPath $config.binding -Raw -Encoding UTF8 | ConvertFrom-Json
$candidate = [IO.Path]::GetFullPath($binding.candidate)
if ((Split-Path -Leaf $candidate) -cnotmatch ('^MediaDock-BT-UX-Beta2-' + $rc + '-[a-z0-9]{4,20}$')) { throw 'Invalid candidate family' }
Assert-NoLink $candidate
$expectedFiles = @{}
foreach ($record in $binding.files) {
    if ($record.path -match '(^/|\\|:|(^|/)\.\.(/|$))' -or $expectedFiles.ContainsKey($record.path)) { throw 'Unsafe or duplicate package member' }
    $path = [IO.Path]::GetFullPath((Join-Path $candidate $record.path))
    if (-not $path.StartsWith($candidate + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Package member escaped root' }
    Assert-NoLink $path
    $file = Get-Item -LiteralPath $path
    if ($file.PSIsContainer -or $file.Length -ne $record.bytes) { throw "Package member size mismatch: $path" }
    Assert-Hash $path $record.sha256
    $expectedFiles[$record.path] = $true
}
foreach ($item in Get-ChildItem -LiteralPath $candidate -Recurse -Force) {
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Package contains a reparse member' }
    if (-not $item.PSIsContainer) {
        $relative = $item.FullName.Substring($candidate.Length + 1).Replace('\', '/')
        if (-not $expectedFiles.ContainsKey($relative)) { throw "Unexpected package member: $relative" }
    }
}
foreach ($required in @('MediaDock.exe', 'tools/bt_host/BtEngineHost.exe', 'tools/manifest.json', 'tools/bt_host/inventory.json')) {
    if (-not $expectedFiles.ContainsKey($required)) { throw "Required package member missing: $required" }
}
$dataRoot = [IO.Path]::GetFullPath($config.data_root)
if ($dataRoot -cne $config.data_root -or $dataRoot.StartsWith('\\') -or $dataRoot.StartsWith($candidate + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid independent data root' }
Assert-NoLink $dataRoot
Write-Host "$rc commit: $($binding.commit)"
Write-Host "Packaged GUI: $candidate\MediaDock.exe"
Write-Host "Fixed acceptance data directory: $dataRoot"
Write-Host 'First launch: select your network explicitly in Settings, then import authorized tasks.'
Write-Host 'After closing: run this same entry again to reuse the database, settings and resume data.'
if ($CheckOnly) { Write-Output ($rc + '_ENTRY_CHECK_PASS'); exit 0 }
$sha = [Security.Cryptography.SHA256]::Create()
try { $key = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($dataRoot.ToLowerInvariant()))).Replace('-', '') }
finally { $sha.Dispose() }
$mutex = New-Object Threading.Mutex($false, ('Local\MediaDock.' + $rc + '.' + $key))
$locked = $false
try {
    try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { throw 'This fixed-data-root entry is already running. Close its GUI first.' }
    [IO.Directory]::CreateDirectory($dataRoot) | Out-Null
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = Join-Path $candidate 'MediaDock.exe'
    $start.WorkingDirectory = $candidate
    $start.UseShellExecute = $false
    foreach ($name in @('PYTHONHOME', 'PYTHONPATH', 'MEDIADOCK_PROJECT_ROOT', 'MEDIADOCK_BT_HOST', 'MEDIADOCK_BT_PYTHON', 'QT_QPA_PLATFORM')) { $start.EnvironmentVariables.Remove($name) }
    $start.EnvironmentVariables['MEDIADOCK_DATA_DIR'] = $dataRoot
    if ($SmokeTest) { $start.Arguments = '--smoke-test' }
    $process = [Diagnostics.Process]::Start($start)
    try { $process.WaitForExit(); $code = $process.ExitCode }
    finally { $process.Dispose() }
    if ($code -ne 0) { throw "Packaged GUI exit code: $code" }
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
