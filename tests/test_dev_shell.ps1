$ErrorActionPreference = "Stop"

$ProjectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$ScriptPath = Join-Path $ProjectRoot "scripts\dev_shell.ps1"
$ScriptText = Get-Content -LiteralPath $ScriptPath -Raw -Encoding UTF8
$PassCount = 0
$FixtureRoot = $null

function Assert-Condition {
    param(
        [Parameter(Mandatory)]
        [bool]$Condition,
        [Parameter(Mandatory)]
        [string]$Name
    )

    if (-not $Condition) {
        throw "FAIL: $Name"
    }

    $script:PassCount++
    Write-Host "PASS: $Name"
}

function Assert-Throws {
    param(
        [Parameter(Mandatory)]
        [scriptblock]$Action,
        [Parameter(Mandatory)]
        [string]$Name,
        [string]$ExpectedMessage
    )

    $ErrorRecord = $null
    try {
        & $Action
    } catch {
        $ErrorRecord = $_
    }

    if ($null -eq $ErrorRecord) {
        throw "FAIL: $Name did not fail"
    }

    if ($ExpectedMessage -and
        $ErrorRecord.Exception.Message -notlike ("*" + $ExpectedMessage + "*")) {
        throw "FAIL: $Name returned an unexpected error: $($ErrorRecord.Exception.Message)"
    }

    $script:PassCount++
    Write-Host "PASS: $Name"
}

try {
    # Static contract checks protect the path-resolution behavior from regressing.
    Assert-Condition (
        $ScriptText -match 'Test-Path\s+-LiteralPath\s+\$ExpectedAbsolutePath\s+-PathType\s+Leaf'
    ) "each expected executable uses Test-Path -LiteralPath -PathType Leaf"
    Assert-Condition (
        $ScriptText -match 'Get-Command\s+\$CommandName\s+-CommandType\s+Application'
    ) "Get-Command is restricted to Application resolution"
    Assert-Condition (
        $ScriptText -match 'Select-Object\s+-First\s+1'
    ) "only the first PATH command result is selected"
    Assert-Condition ($ScriptText -match '\$Command\.Path') "the resolved command uses .Path"
    Assert-Condition ($ScriptText -notmatch '\.Source\b') "the resolved command does not use .Source"
    Assert-Condition ($ScriptText -notmatch 'Set-ExecutionPolicy') "ExecutionPolicy is not modified"
    Assert-Condition ($ScriptText -notmatch '\[Environment\]::SetEnvironmentVariable') "persistent environment is not modified"

    foreach ($ExpectedFragment in @(
        ".venv\Scripts\python.exe",
        "tools\yt-dlp\yt-dlp.exe",
        "tools\ffmpeg\ffmpeg.exe",
        "tools\ffmpeg\ffprobe.exe",
        "tools\deno\deno.exe"
    )) {
        Assert-Condition (
            $ScriptText.IndexOf($ExpectedFragment, [StringComparison]::OrdinalIgnoreCase) -ge 0
        ) "expected path is declared: $ExpectedFragment"
    }

    # Load only the validator function.  The production script is not run in
    # this process, so the test cannot alter the caller's PATH or environment.
    . $ScriptPath -DefineOnly

    $FixtureRoot = Join-Path ([IO.Path]::GetTempPath()) (
        "MediaDock-dev-shell-test-" + [Guid]::NewGuid().ToString("N")
    )
    $Expected = [ordered]@{
        python  = Join-Path $FixtureRoot ".venv\Scripts\python.exe"
        "yt-dlp" = Join-Path $FixtureRoot "tools\yt-dlp\yt-dlp.exe"
        ffmpeg  = Join-Path $FixtureRoot "tools\ffmpeg\ffmpeg.exe"
        ffprobe = Join-Path $FixtureRoot "tools\ffmpeg\ffprobe.exe"
        deno    = Join-Path $FixtureRoot "tools\deno\deno.exe"
    }

    foreach ($ExpectedPath in $Expected.Values) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $ExpectedPath) | Out-Null
        New-Item -ItemType File -Force -Path $ExpectedPath | Out-Null
    }

    $ResolverExpected = $Expected
    $ProjectFirstResolver = {
        param([string]$Name)
        [pscustomobject]@{
            CommandType = "Application"
            Path = [string]$ResolverExpected[$Name]
        }
    }.GetNewClosure()

    # A WindowsApps alias after the project executable must be ignored.
    $WindowsAppsPython = "C:\Users\EikiChen\AppData\Local\Microsoft\WindowsApps\python.exe"
    $AliasSecondResolver = {
        param([string]$Name)
        [pscustomobject]@{
            CommandType = "Application"
            Path = [string]$ResolverExpected[$Name]
        }
        if ($Name -eq "python") {
            [pscustomobject]@{
                CommandType = "Application"
                Path = $WindowsAppsPython
            }
        }
    }.GetNewClosure()
    $AliasResolved = Test-MediaDockExpectedCommand `
        -CommandName "python" `
        -ExpectedPath $Expected.python `
        -CommandResolver $AliasSecondResolver
    Assert-Condition (
        [StringComparer]::OrdinalIgnoreCase.Equals(
            [IO.Path]::GetFullPath($AliasResolved),
            [IO.Path]::GetFullPath($Expected.python)
        )
    ) "second WindowsApps python candidate still passes"

    # The normal project-first resolution also passes for every local tool.
    foreach ($ExpectedCommand in $Expected.GetEnumerator()) {
        $Resolved = Test-MediaDockExpectedCommand `
            -CommandName $ExpectedCommand.Key `
            -ExpectedPath $ExpectedCommand.Value `
            -CommandResolver $ProjectFirstResolver
        Assert-Condition (
            [StringComparer]::OrdinalIgnoreCase.Equals(
                [IO.Path]::GetFullPath($Resolved),
                [IO.Path]::GetFullPath($ExpectedCommand.Value)
            )
        ) "project executable is first: $($ExpectedCommand.Key)"
    }

    # A system python before the project python is an explicit failure.
    $SystemPython = "C:\Python312\python.exe"
    $SystemFirstResolver = {
        param([string]$Name)
        if ($Name -eq "python") {
            [pscustomobject]@{
                CommandType = "Application"
                Path = $SystemPython
            }
        }
        [pscustomobject]@{
            CommandType = "Application"
            Path = [string]$ResolverExpected[$Name]
        }
    }.GetNewClosure()
    Assert-Throws `
        -Action {
            Test-MediaDockExpectedCommand `
                -CommandName "python" `
                -ExpectedPath $Expected.python `
                -CommandResolver $SystemFirstResolver
        } `
        -Name "system python first fails" `
        -ExpectedMessage "PATH resolution mismatch"

    # A missing project-local tool fails before PATH resolution is accepted.
    Remove-Item -LiteralPath $Expected.deno -Force
    Assert-Throws `
        -Action {
            Test-MediaDockExpectedCommand `
                -CommandName "deno" `
                -ExpectedPath $Expected.deno `
                -CommandResolver $ProjectFirstResolver
        } `
        -Name "missing local tool fails" `
        -ExpectedMessage "project-local executable is missing"
} catch {
    Write-Error $_
    exit 1
} finally {
    if ($FixtureRoot -and (Test-Path -LiteralPath $FixtureRoot)) {
        $ResolvedFixture = [IO.Path]::GetFullPath($FixtureRoot)
        $AllowedTempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
        if (-not $ResolvedFixture.StartsWith($AllowedTempRoot, [StringComparison]::OrdinalIgnoreCase) -or
            (Split-Path -Leaf $ResolvedFixture) -notmatch '^MediaDock-dev-shell-test-[0-9a-f]{32}$') {
            throw "Refusing cleanup outside the owned test fixture"
        }
        Remove-Item -LiteralPath $ResolvedFixture -Recurse -Force
    }
}

Write-Host "PowerShell dev_shell tests passed: $PassCount"
