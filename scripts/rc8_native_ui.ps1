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
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class Rc8OwnedTabClick {
    [StructLayout(LayoutKind.Sequential)] struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] struct RECT { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
    [DllImport("user32.dll")] static extern bool ScreenToClient(IntPtr window, ref POINT point);
    [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr window, out RECT rect);
    [DllImport("user32.dll", SetLastError=true)] static extern bool PostMessage(IntPtr window, uint message, IntPtr wparam, IntPtr lparam);
    public static void Click(IntPtr window, int process, double left, double top, double width, double height) {
        uint actual;
        GetWindowThreadProcessId(window, out actual);
        if (actual != (uint)process || width <= 0 || height <= 0) throw new InvalidOperationException("Owned tab identity or bounds changed");
        IntPtr previous = SetThreadDpiAwarenessContext(new IntPtr(-4));
        if (previous == IntPtr.Zero) throw new InvalidOperationException("DPI context unavailable");
        try {
            POINT point = new POINT { X=(int)Math.Round(left+width/2), Y=(int)Math.Round(top+height/2) };
            RECT client;
            if (!ScreenToClient(window, ref point) || !GetClientRect(window, out client)
                || point.X < 0 || point.Y < 0 || point.X >= client.Right || point.Y >= client.Bottom
                || point.X > 32767 || point.Y > 32767) throw new InvalidOperationException("Owned tab outside client area");
            IntPtr position = new IntPtr((point.Y << 16) | point.X);
            if (!PostMessage(window, 0x200, IntPtr.Zero, position)
                || !PostMessage(window, 0x201, new IntPtr(1), position)
                || !PostMessage(window, 0x202, IntPtr.Zero, position)) throw new InvalidOperationException("Owned tab mouse delivery failed");
        } finally { SetThreadDpiAwarenessContext(previous); }
    }
}
'@
function Scroll-Owned([object]$Target, [int]$Delta, [int]$Steps, [double]$Fraction = -1) {
    $bounds = $Target.Current.BoundingRectangle
    if ($bounds.IsEmpty -or $bounds.Width -lt 20 -or $bounds.Height -lt 20) { throw 'No scroll bounds' }
    # Both queue and Tracker ListViews expose their real viewport. Bind the
    # scrollbar to that viewport's descendants; dialog siblings may expose
    # identical AutomationIds and a reused row is not a viewport.
    $bars = @(foreach ($node in $Target.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
        if ($node.Current.ControlType -ne [System.Windows.Automation.ControlType]::ScrollBar -or $node.Current.IsOffscreen -or -not $node.Current.IsEnabled) { continue }
        $bar = $node.Current.BoundingRectangle
        if ($bar.Height -le $bar.Width -or [Math]::Abs($bar.Left - $bounds.Right) -gt 80) { continue }
        $pattern = $null
        if ($node.TryGetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern,[ref]$pattern) -and
            -not $pattern.Current.IsReadOnly -and $pattern.Current.Maximum -gt $pattern.Current.Minimum) { $node }
    })
    Trace-Step 'scroll_viewport' ([ordered]@{id=$Target.Current.AutomationId;runtime_id=@($Target.GetRuntimeId());
        bounds=@($bounds.Left,$bounds.Top,$bounds.Width,$bounds.Height);bar_count=$bars.Count})
    if ($bars.Count -ne 1) { throw 'Viewport scroll range not unique' }
    $pattern = $bars[0].GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern)
    $before = $pattern.Current.Value
    if ($Fraction -ge 0) {
        if ($Fraction -gt 1) { throw 'Viewport fraction outside range' }
        $pattern.SetValue($pattern.Current.Minimum + $Fraction * ($pattern.Current.Maximum - $pattern.Current.Minimum))
        Trace-Step 'scroll_range' ([ordered]@{before=$before; after=$pattern.Current.Value; fraction=$Fraction})
        return
    }
    for ($step = 0; $step -lt $Steps; $step++) {
        $value = $pattern.Current.Value - ($Delta / 120) * ($pattern.Current.Maximum - $pattern.Current.Minimum) / 10
        $pattern.SetValue([Math]::Max($pattern.Current.Minimum,[Math]::Min($pattern.Current.Maximum,$value)))
    }
}
$identity = [Diagnostics.Process]::GetProcessById($ProcessId)
try {
    if ($identity.HasExited -or $identity.StartTime.ToUniversalTime().ToFileTimeUtc() -ne $CreationTime) { throw 'Owned process identity changed' }
    $window = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]$WindowHandle)
    if ($null -eq $window -or $window.Current.ProcessId -ne $ProcessId -or $window.Current.Name -notlike 'MediaDock*') { throw 'Owned window identity changed' }
    $requestData = Get-Content -LiteralPath $Request -Raw -Encoding UTF8 | ConvertFrom-Json
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $nodes = @($window.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition))
    if ($nodes.Count -gt 3000) { throw 'Unbounded accessibility tree' }
    $findMs = $watch.Elapsed.TotalMilliseconds
    $staleNodes = 0
    $invokeCalls = 0
    $invokeAttempts = 0
$secondBlocked = ''
    function Trace-Step([string]$Stage, [object]$Detail) {
        [Console]::Error.WriteLine(([ordered]@{stage=$Stage; elapsed_ms=$watch.Elapsed.TotalMilliseconds; detail=$Detail} | ConvertTo-Json -Depth 3 -Compress))
    }
    if ($requestData.action -eq 'scroll_settings') {
        $scrollbars = @(foreach ($node in $nodes) {
            if ($node.Current.ControlType -ne [System.Windows.Automation.ControlType]::ScrollBar -or $node.Current.IsOffscreen -or -not $node.Current.IsEnabled) { continue }
            $bounds = $node.Current.BoundingRectangle
            $pattern = $null
            if ($bounds.Height -gt $bounds.Width -and $node.TryGetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern,[ref]$pattern) -and
                -not $pattern.Current.IsReadOnly -and $pattern.Current.Maximum -gt $pattern.Current.Minimum) { $node }
        })
        if ($scrollbars.Count -ne 1) { throw 'Settings scroll range not unique' }
        $pattern = $scrollbars[0].GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern)
        $pattern.SetValue($pattern.Current.Maximum)
        $rows = @()
    } elseif ($requestData.action -eq 'range_probe') {
        $scrollbars = @(foreach ($node in $nodes) {
            if ($node.Current.ControlType -ne [System.Windows.Automation.ControlType]::ScrollBar -or $node.Current.IsOffscreen) { continue }
            $pattern = $null
            if ($node.TryGetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern,[ref]$pattern) -and
                -not $pattern.Current.IsReadOnly -and $pattern.Current.Maximum -gt $pattern.Current.Minimum) { $node }
        })
        if ($scrollbars.Count -ne 1) { throw 'Owned scroll range not unique' }
        $pattern = $scrollbars[0].GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern)
        $before = $pattern.Current.Value
        $pattern.SetValue(($pattern.Current.Minimum + $pattern.Current.Maximum) / 2)
        Start-Sleep -Milliseconds 150
        $rows = @([ordered]@{before=$before; after=$pattern.Current.Value})
    } elseif ($requestData.action -in @('snapshot','geometry')) {
        # No URL/value/help text projection. IDs and enabled/visible flags only.
        $rows = @(foreach ($node in $nodes) {
            try {
                $current = $node.Current
                if ($current.ControlType -isnot [System.Windows.Automation.ControlType]) { continue }
                $item = [ordered]@{id=$current.AutomationId; enabled=$current.IsEnabled; offscreen=$current.IsOffscreen; type=$current.ControlType.ProgrammaticName}
                if ($current.ControlType -eq [System.Windows.Automation.ControlType]::Group) {
                    $description = $current.HelpText
                    if ($description -cmatch '^task_id=[0-9a-f-]{36};queue=(bt|http|video);registered=(true|false)$') { $item.task_identity = $description }
                }
                if ($current.ControlType -eq [System.Windows.Automation.ControlType]::ListItem) {
                    $selection = $null
                    if ($node.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern,[ref]$selection)) {
                        $item.selected = $selection.Current.IsSelected
                    }
                }
                if ($requestData.action -eq 'geometry' -or $current.ControlType -eq [System.Windows.Automation.ControlType]::ListItem) {
                    $bounds = $current.BoundingRectangle
                    $item.bounds = @($bounds.Left,$bounds.Top,$bounds.Width,$bounds.Height)
                    $pattern = $null
                    $item.scroll_pattern = $node.TryGetCurrentPattern([System.Windows.Automation.ScrollPattern]::Pattern,[ref]$pattern)
                    if ($current.ControlType -eq [System.Windows.Automation.ControlType]::ScrollBar) {
                        $pattern = $null
                        $item.range_pattern = $node.TryGetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern,[ref]$pattern)
                        if ($item.range_pattern) { $item.range = @($pattern.Current.Value,$pattern.Current.Minimum,$pattern.Current.Maximum,$pattern.Current.IsReadOnly) }
                    }
                }
                $item
            } catch [System.Windows.Automation.ElementNotAvailableException] { $staleNodes++ }
        })
    } else {
        if ($requestData.PSObject.Properties.Name -contains 'task_id') {
            if ([string]$requestData.task_id -cnotmatch '^[0-9a-f-]{36}$') { throw 'Invalid task identity' }
            if ($requestData.queue_kind -notin @('bt','http','video')) { throw 'Invalid queue identity' }
            $lists = @($nodes | Where-Object {
                $_.Current.AutomationId -ceq ($requestData.queue_kind+'TaskList') -or
                $_.Current.AutomationId.EndsWith('.' + $requestData.queue_kind + 'TaskList', [StringComparison]::Ordinal)
            })
            if ($lists.Count -ne 1 -or $lists[0].Current.IsOffscreen) { throw 'Owned queue viewport unavailable' }
            $clipBounds = $lists[0].Current.BoundingRectangle
            if ($clipBounds.IsEmpty -or $clipBounds.Width -lt 20 -or $clipBounds.Height -lt 20) { throw 'Owned queue viewport bounds invalid' }
            $located = $false
            # The viewport can hold only one complete card. Endpoints/middle
            # alone can clip both middle cards' grouping out of UIA. Probe the
            # four-card thirds too, with one range operation per position.
            $positions = @(1.0,0.0,(1.0/3.0),(2.0/3.0),0.5)
            for ($seek = 0; $seek -le $positions.Count; $seek++) {
                Trace-Step 'queue_seek_begin' $seek
                $nodes = @($window.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition))
                $cards = @($nodes | Where-Object { $_.Current.AutomationId.StartsWith('task_id=' + $requestData.task_id + ';', [StringComparison]::Ordinal) })
                Trace-Step 'queue_seek_cards' ([ordered]@{seek=$seek; cards=$cards.Count; nodes=$nodes.Count})
                Trace-Step 'queue_enumerated_ids' @($nodes | Where-Object { $_.Current.AutomationId -match '^task_id=[0-9a-f-]{36};queue=(bt|http|video);registered=(true|false)$' } | ForEach-Object { $_.Current.AutomationId })
                if ($cards.Count -eq 1) {
                    $buttons = @($cards[0].FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition) | Where-Object {
                        $_.Current.AutomationId.EndsWith('.' + $requestData.id_suffix, [StringComparison]::Ordinal) -and -not $_.Current.IsOffscreen
                    })
                    if ($buttons.Count -eq 1) {
                        $buttonBounds = $buttons[0].Current.BoundingRectangle
                        $unclipped = $buttonBounds.Width -gt 0 -and $buttonBounds.Height -gt 0 -and
                            $buttonBounds.Top -ge $clipBounds.Top -and $buttonBounds.Bottom -le $clipBounds.Bottom -and
                            $buttonBounds.Left -ge $clipBounds.Left -and $buttonBounds.Right -le $clipBounds.Right
                        if ($unclipped) { $located = $true; break }
                    }
                }
                if ($seek -eq $positions.Count) { break }
                Scroll-Owned $lists[0] 0 1 $positions[$seek]
                Trace-Step 'queue_seek_scrolled' $seek
                Start-Sleep -Milliseconds 100
            }
            if (-not $located) { throw 'UUID-bound task button not visible after bounded scroll' }
            if ($cards.Count -ne 1) { throw 'Owned task card not unique' }
            $nodes = @($cards[0].FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition))
        }
        $trackerViewport = $null
        if ($requestData.action -eq 'select_tracker') {
            $viewports = @($nodes | Where-Object { $_.Current.AutomationId -ceq 'trackerList' -and -not $_.Current.IsOffscreen })
            if ($viewports.Count -ne 1) { throw 'Tracker viewport unavailable' }
            if ($viewports[0].Current.ProcessId -ne $ProcessId -or -not $viewports[0].Current.IsEnabled) { throw 'Tracker viewport owner changed' }
            $trackerViewport = $viewports[0].Current.BoundingRectangle
            if ($trackerViewport.IsEmpty -or $trackerViewport.Width -lt 20 -or $trackerViewport.Height -lt 20) { throw 'Tracker viewport bounds invalid' }
            $targets = @($viewports[0].FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition) | Where-Object {
                $current = $_.Current
                $rowBounds = $current.BoundingRectangle
                $current.ControlType -eq [System.Windows.Automation.ControlType]::ListItem -and
                    $current.AutomationId -cmatch '\.trackerRow_[0-9a-f]{32}$' -and $current.IsEnabled -and -not $current.IsOffscreen -and
                    $rowBounds.Width -gt 20 -and $rowBounds.Height -gt 20 -and
                    $rowBounds.Top -ge $trackerViewport.Top -and $rowBounds.Bottom -le $trackerViewport.Bottom -and
                    $rowBounds.Left -ge $trackerViewport.Left -and $rowBounds.Right -le $trackerViewport.Right
            } | Sort-Object { $_.Current.BoundingRectangle.Top } | Select-Object -First 1)
        } else {
        $targets = @(if ($requestData.PSObject.Properties.Name -contains 'id_suffix') {
            $nodes | Where-Object { $_.Current.AutomationId -ceq $requestData.id_suffix -or $_.Current.AutomationId.EndsWith('.' + $requestData.id_suffix, [StringComparison]::Ordinal) }
        } else { $nodes | Where-Object { $_.Current.Name -ceq $requestData.name -and -not $_.Current.IsOffscreen } })
        }
        if ($targets.Count -ne 1) { throw "UI target count $($targets.Count)" }
        $target = $targets[0]
        if ($target.Current.ProcessId -ne $ProcessId -or -not $target.Current.IsEnabled -or $target.Current.IsOffscreen) { throw 'UI target unavailable' }
        $pattern = $null
        switch ($requestData.action) {
            'toggle' {
                if ($requestData.checked -isnot [bool]) { throw 'Boolean checkbox state required' }
                if (-not $target.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern,[ref]$pattern)) { throw 'Checkbox toggle unavailable' }
                $before = $pattern.Current.ToggleState
                if ($before -eq [System.Windows.Automation.ToggleState]::Indeterminate) { throw 'Indeterminate checkbox' }
                $desired = if ($requestData.checked) { [System.Windows.Automation.ToggleState]::On } else { [System.Windows.Automation.ToggleState]::Off }
                if ($before -ne $desired) { $invokeAttempts++; $pattern.Toggle(); $invokeCalls++ }
                if ($pattern.Current.ToggleState -ne $desired) { throw 'Checkbox state not confirmed' }
                Trace-Step 'checkbox_confirmed' ([ordered]@{id=$target.Current.AutomationId;checked=$requestData.checked})
            }
            'select_tracker' {
                $bounds = $target.Current.BoundingRectangle
                $trackerViewport = $viewports[0].Current.BoundingRectangle
                if ($bounds.Top -lt $trackerViewport.Top -or $bounds.Bottom -gt $trackerViewport.Bottom -or
                    $bounds.Left -lt $trackerViewport.Left -or $bounds.Right -gt $trackerViewport.Right) { throw 'Tracker row moved outside viewport' }
                $trackerId = $target.Current.AutomationId.Split('.')[-1]
                Trace-Step 'tracker_row_click' ([ordered]@{id=$trackerId;runtime_id=@($target.GetRuntimeId());
                    bounds=@($bounds.Left,$bounds.Top,$bounds.Width,$bounds.Height);
                    viewport=@($trackerViewport.Left,$trackerViewport.Top,$trackerViewport.Width,$trackerViewport.Height)})
                $invokeAttempts++
                [Rc8OwnedTabClick]::Click([IntPtr]$WindowHandle,$ProcessId,$bounds.Left,$bounds.Top,$bounds.Width,$bounds.Height)
                $invokeCalls++
            }
            'number' {
                if (-not $target.TryGetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern,[ref]$pattern)) { throw 'Editable number unavailable' }
                $value = [double]$requestData.value
                if ($pattern.Current.IsReadOnly -or [double]::IsNaN($value) -or [double]::IsInfinity($value) -or $value -lt $pattern.Current.Minimum -or $value -gt $pattern.Current.Maximum) { throw 'Number outside UI range' }
                $pattern.SetValue($value)
            }
            'double_invoke' {
                if (-not $target.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern,[ref]$pattern)) { throw 'Invoke unavailable' }
                $invokeAttempts++
                $pattern.Invoke()
                $invokeCalls++
                $invokeAttempts++
                try {
                    if ($target.Current.IsEnabled) { $pattern.Invoke(); $invokeCalls++ }
                    else { $secondBlocked = 'disabled' }
                }
                catch [System.Windows.Automation.ElementNotAvailableException] { $staleNodes++; $secondBlocked = 'stale' }
            }
            'invoke' {
                $invokeAttempts++
                if ($target.Current.ControlType -eq [System.Windows.Automation.ControlType]::TabItem -or
                    $target.Current.AutomationId -match '\.trackerRow_[0-9a-f]{32}$') {
                    Trace-Step 'tab_patterns' @($target.GetSupportedPatterns() | ForEach-Object { $_.ProgrammaticName })
                    # Qt's UIA tab Select returned true without changing pages;
                    # Tracker delegates also reject SetFocus. Deliver a real
                    # owned mouse sequence, then verify the actual page/selection.
                    $bounds = $target.Current.BoundingRectangle
                    [Rc8OwnedTabClick]::Click([IntPtr]$WindowHandle,$ProcessId,$bounds.Left,$bounds.Top,$bounds.Width,$bounds.Height)
                    Trace-Step 'owned_mouse_delivered' $target.Current.AutomationId
                } else {
                    if (-not $target.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) { throw 'Invoke unavailable' }
                    Trace-Step 'invoke_begin' $target.Current.AutomationId
                    $pattern.Invoke()
                }
                $invokeCalls++
            }
            'scroll' {
                $delta = [int]$requestData.delta
                if ($delta -ne -960 -and $delta -ne 960) { throw 'Invalid bounded scroll' }
                Scroll-Owned $target $delta 4
            }
            default { throw 'Unsupported action' }
        }
        $rows = @(if ($requestData.action -eq 'select_tracker') { [ordered]@{tracker_id=$trackerId} })
    }
    $watch.Stop()
    [ordered]@{action=$requestData.action; find_ms=$findMs; uia_total_ms=$watch.Elapsed.TotalMilliseconds; stale_nodes=$staleNodes; invoke_calls=$invokeCalls; invoke_attempts=$invokeAttempts; second_blocked=$secondBlocked; nodes=$rows} | ConvertTo-Json -Depth 4 -Compress
} finally { $identity.Dispose() }
