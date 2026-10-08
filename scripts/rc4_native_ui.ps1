param(
    [Parameter(Mandatory)][long]$WindowHandle,
    [Parameter(Mandatory)][int]$ProcessId,
    [Parameter(Mandatory)][long]$CreationTime,
    [Parameter(Mandatory)][string]$Request
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$identity = [Diagnostics.Process]::GetProcessById($ProcessId)
try {
    if ($identity.HasExited -or $identity.StartTime.ToUniversalTime().ToFileTimeUtc() -ne $CreationTime) { throw 'Owned GUI creation identity mismatch' }
    $identity.Handle | Out-Null
$window = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]$WindowHandle)
if ($null -eq $window -or $window.Current.ProcessId -ne $ProcessId -or $window.Current.Name -notlike 'MediaDock*') { throw 'Owned MediaDock window identity mismatch' }
$requestData = Get-Content -LiteralPath $Request -Raw -Encoding UTF8 | ConvertFrom-Json
$invokeCalls = 0
$nodes = @($window.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition))
if ($nodes.Count -gt 3000) { throw 'Unexpected accessibility tree size' }
if ($requestData.action -eq 'capture') {
    Add-Type -AssemblyName System.Drawing
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
[StructLayout(LayoutKind.Sequential)]
public struct Rc4WindowRectangle {
    public int Left;
    public int Top;
    public int Right;
    public int Bottom;
}
public static class Rc4OwnedWindowCapture {
    [DllImport("user32.dll", SetLastError=true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool PrintWindow(IntPtr hwnd, IntPtr deviceContext, uint flags);
    [DllImport("user32.dll", SetLastError=true)]
    public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll", SetLastError=true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool GetWindowRect(IntPtr hwnd, out Rc4WindowRectangle rectangle);
}
'@
    $previousDpiContext = [Rc4OwnedWindowCapture]::SetThreadDpiAwarenessContext([IntPtr](-4))
    if ($previousDpiContext -eq [IntPtr]::Zero) { throw 'Per-monitor window capture context unavailable' }
    $bitmap = $null
    $graphics = $null
    try {
        $bounds = New-Object Rc4WindowRectangle
        if (-not [Rc4OwnedWindowCapture]::GetWindowRect([IntPtr]$WindowHandle, [ref]$bounds)) { throw 'Owned window rectangle unavailable' }
        $captureWidth = $bounds.Right - $bounds.Left
        $captureHeight = $bounds.Bottom - $bounds.Top
        if ($captureWidth -lt 20 -or $captureHeight -lt 20 -or $captureWidth -gt 8192 -or $captureHeight -gt 8192) { throw 'Capture target has invalid bounds' }
        $bitmap = New-Object Drawing.Bitmap($captureWidth, $captureHeight)
        $graphics = [Drawing.Graphics]::FromImage($bitmap)
        $deviceContext = $graphics.GetHdc()
        try {
            if (-not [Rc4OwnedWindowCapture]::PrintWindow([IntPtr]$WindowHandle, $deviceContext, 2)) { throw 'Owned window rendering failed' }
        } finally { $graphics.ReleaseHdc($deviceContext) }
        $bitmap.Save([string]$requestData.path, [Drawing.Imaging.ImageFormat]::Png)
    } finally {
        if ($null -ne $graphics) { $graphics.Dispose() }
        if ($null -ne $bitmap) { $bitmap.Dispose() }
        if ([Rc4OwnedWindowCapture]::SetThreadDpiAwarenessContext($previousDpiContext) -eq [IntPtr]::Zero) { throw 'Capture DPI context restore failed' }
    }
} elseif ($requestData.action -ne 'snapshot') {
    if ($requestData.PSObject.Properties.Name -contains 'task_id') {
        if ([string]$requestData.task_id -cnotmatch '^[0-9a-f-]{36}$') { throw 'Invalid scoped task identity' }
        $cards = @($nodes | Where-Object { $_.Current.AutomationId.StartsWith('task_id=' + $requestData.task_id + ';', [StringComparison]::Ordinal) })
        if ($cards.Count -ne 1) { throw 'Expected exactly one owned task card' }
        $nodes = @($cards[0].FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition))
    }
    $namedNodes = @(if ($requestData.PSObject.Properties.Name -contains 'id_suffix') {
        $nodes | Where-Object { $_.Current.AutomationId.EndsWith('.' + $requestData.id_suffix, [StringComparison]::Ordinal) }
    } else { $nodes | Where-Object { $_.Current.Name -ceq $requestData.name } })
    if ($namedNodes.Count -ne 1) { throw "Expected exactly one requested UI element; found $($namedNodes.Count)" }
    $target = $namedNodes[0]
    if ($target.Current.ProcessId -ne $ProcessId -or -not $target.Current.IsEnabled) { throw 'UI target no longer belongs to the enabled product window' }
    $pattern = $null
    switch ($requestData.action) {
        'invoke' {
            if (-not $target.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) { throw 'Invoke pattern unavailable' }
            $pattern.Invoke()
            $invokeCalls++
        }
        'double_invoke' {
            if (-not $target.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) { throw 'Invoke pattern unavailable' }
            $pattern.Invoke()
            $invokeCalls++
            if ($target.Current.IsEnabled) { $pattern.Invoke(); $invokeCalls++ }
        }
        'number' {
            if (-not $target.TryGetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern, [ref]$pattern)) { throw 'Editable range pattern unavailable' }
            $number = [double]$requestData.value
            if ($pattern.Current.IsReadOnly -or $number -lt $pattern.Current.Minimum -or $number -gt $pattern.Current.Maximum -or [double]::IsNaN($number)) { throw 'Requested number outside editable UI range' }
            $pattern.SetValue($number)
        }
        'value' {
            if (-not $target.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) { throw 'Editable value pattern unavailable' }
            $pattern.SetValue([string]$requestData.value)
        }
        'toggle' {
            if (-not $target.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$pattern)) { throw 'Toggle pattern unavailable' }
            $pattern.Toggle()
        }
        'scroll_bottom' {
            Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class Rc4OwnedWindowInput {
    [DllImport("user32.dll", SetLastError=true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool PostMessageW(IntPtr hwnd, uint message, IntPtr wparam, IntPtr lparam);
}
'@
            $bounds = $target.Current.BoundingRectangle
            if ($bounds.IsEmpty -or $bounds.Width -lt 20 -or $bounds.Height -lt 20) { throw 'Scroll target has no visible bounds' }
            # Wheel events land in the ScrollView's own left margin, avoiding
            # nested editable/list viewports. Only this owned HWND receives them.
            $scrollX = [int]($bounds.Left + 6)
            $scrollY = [int]($bounds.Top + $bounds.Height / 2)
            $coordinates = (($scrollY -band 65535) -shl 16) -bor ($scrollX -band 65535)
            $wheelDelta = (-960 -shl 16)
            for ($step = 0; $step -lt 12; $step++) {
                if (-not [Rc4OwnedWindowInput]::PostMessageW([IntPtr]$WindowHandle, 0x20A, [IntPtr]$wheelDelta, [IntPtr]$coordinates)) { throw 'Owned scroll event failed' }
                Start-Sleep -Milliseconds 30
            }
        }
        default { throw 'Unsupported UI operation' }
    }
}
$rows = if ($requestData.action -eq 'snapshot') { foreach ($node in $nodes) {
    $current = $node.Current
    if ($current.ControlType -isnot [System.Windows.Automation.ControlType]) { continue }
    $value = $null; $pattern = $null
    if ($node.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) { $value = $pattern.Current.Value }
    [ordered]@{name=$current.Name; id=$current.AutomationId; type=$current.ControlType.ProgrammaticName; enabled=$current.IsEnabled; offscreen=$current.IsOffscreen; value=$value; description=$current.HelpText}
} }
[ordered]@{window=$window.Current.Name; pid=$ProcessId; action=$requestData.action; invoke_calls=$invokeCalls; nodes=@($rows)} | ConvertTo-Json -Depth 5 -Compress
} finally { $identity.Dispose() }
