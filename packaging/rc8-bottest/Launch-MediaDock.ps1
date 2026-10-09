param([string]$DataDirectory, [switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
# Child-process environment only; do not inherit PowerShell 7 module directories into PS5.
$env:PSModulePath = Join-Path $PSHOME 'Modules'
$package = [IO.Path]::GetFullPath($PSScriptRoot)
function No-Link([string]$Path) {
    $cursor = [IO.Path]::GetFullPath($Path)
    while ($cursor) {
        if ((Test-Path -LiteralPath $cursor) -and ((Get-Item -LiteralPath $cursor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Reparse paths are not supported.' }
        $parent = [IO.Directory]::GetParent($cursor)
        $cursor = if ($parent) { $parent.FullName } else { $null }
    }
}
No-Link $package
$inventory = Get-Content -LiteralPath (Join-Path $package 'rc8-input-inventory.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($inventory.commit -cne '36bbfbca8ab2b5fd4fa1099f0453e5740adb2c2b' -or @($inventory.files).Count -ne 38) { throw 'Wrong RC8 identity.' }
foreach ($entry in $inventory.files) {
    if ($entry.path -match '(^/|\\|:|(^|/)\.\.(/|$))') { throw 'Unsafe inventory path.' }
    $path = Join-Path $package $entry.path
    No-Link $path
    if ((Get-Item -LiteralPath $path).Length -ne $entry.bytes -or (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -cne $entry.sha256) { throw ('RC8 payload mismatch: ' + $entry.path) }
}
if (-not $DataDirectory) { $DataDirectory = Join-Path $env:LOCALAPPDATA ('MediaDock-BOTTEST\' + $inventory.data_namespace) }
$data = [IO.Path]::GetFullPath($DataDirectory)
if (-not [IO.Path]::IsPathRooted($DataDirectory) -or $data.StartsWith('\\') -or $data.Equals($package, [StringComparison]::OrdinalIgnoreCase) -or $data.StartsWith($package + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Use an absolute independent local data directory.' }
No-Link $data
Write-Host 'MediaDock 0.3.0-beta2 RC8 BOT TEST BUILD - Pre-release / Testing'
Write-Host ('Persistent data directory: ' + $data)
Write-Host 'Configure the network in Settings. Close normally; reopen this same entry to retain tasks.'
if ($CheckOnly) { Write-Output 'RC8_PACKAGE_CHECK_PASS'; exit 0 }
$scope = $env:LOCALAPPDATA.ToLowerInvariant().Replace('\','_').Replace(':','_').Replace(',','_')
$dataScope = $data.ToLowerInvariant().Replace('\','_').Replace(':','_').Replace(',','_')
$gate = New-Object Threading.Mutex($false, ('Global\MediaDock.RC8.BOTTEST.Install-' + $scope))
$run = New-Object Threading.Mutex($false, ('Global\MediaDock.RC8.BOTTEST.Run-' + $scope))
$dataRun = New-Object Threading.Mutex($false, ('Global\MediaDock.RC8.BOTTEST.Data-' + $dataScope))
$gateHeld = $false; $runHeld = $false; $dataHeld = $false; $owner = $null
try {
    try { $gateHeld = $gate.WaitOne(0) } catch [Threading.AbandonedMutexException] { $gateHeld = $true }
    if (-not $gateHeld) { throw 'Installation or uninstall is active. Try again after it finishes.' }
    try { $runHeld = $run.WaitOne(0) } catch [Threading.AbandonedMutexException] { $runHeld = $true }
    if (-not $runHeld) { throw 'Another BOT TEST launcher is active. Close it normally first.' }
    try { $dataHeld = $dataRun.WaitOne(0) } catch [Threading.AbandonedMutexException] { $dataHeld = $true }
    if (-not $dataHeld) { throw 'This data directory has another active writer. Close it normally first.' }
    $marker = Join-Path $data 'rc8-bottest-data.json'
    if (Test-Path -LiteralPath $data) {
        if (-not (Test-Path -LiteralPath $marker) -and @(Get-ChildItem -LiteralPath $data -Force).Count) { throw 'Existing unmarked data refused; use a new isolated data directory.' }
        if (Test-Path -LiteralPath $marker) {
            $old = Get-Content -LiteralPath $marker -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($old.family -cne 'MediaDock-RC8-BOTTEST') { throw 'Unrelated data marker refused.' }
        }
    }
    [IO.Directory]::CreateDirectory($data) | Out-Null
    if (-not (Test-Path -LiteralPath $marker)) { '{"family":"MediaDock-RC8-BOTTEST","version":1}' | Set-Content -LiteralPath $marker -Encoding UTF8 }
    Add-Type -Path (Join-Path $package 'LauncherJob.cs')
    $owner = New-Object Rc8Package.ChildJob
    $variables = New-Object 'Collections.Generic.SortedDictionary[string,string]' ([StringComparer]::OrdinalIgnoreCase)
    foreach ($entry in [Environment]::GetEnvironmentVariables().GetEnumerator()) { $variables[[string]$entry.Key] = [string]$entry.Value }
    $variables['MEDIADOCK_DATA_DIR'] = $data
    $variables.Remove('MEDIADOCK_PROJECT_ROOT') | Out-Null
    $variables.Remove('MEDIADOCK_TOOL_ROOT') | Out-Null
    $variables.Remove('PYTHONHOME') | Out-Null
    $variables.Remove('PYTHONPATH') | Out-Null
    $block = ''
    foreach ($entry in $variables.GetEnumerator()) { $block += $entry.Key + '=' + $entry.Value + [char]0 }
    $block += [char]0
    $owner.Start((Join-Path $package 'MediaDock.exe'), $package, $block)
    $gate.ReleaseMutex(); $gateHeld = $false
    $code = $owner.Wait()
    if ($code -ne 0) { throw ('MediaDock exited with code ' + $code) }
} finally {
    if ($owner) { $owner.Dispose() }
    if ($dataHeld) { $dataRun.ReleaseMutex() }
    if ($runHeld) { $run.ReleaseMutex() }
    if ($gateHeld) { $gate.ReleaseMutex() }
    $dataRun.Dispose(); $run.Dispose(); $gate.Dispose()
}
