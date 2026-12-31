param([switch]$LibraryOnly, [switch]$Persistent)
$ErrorActionPreference = 'Stop'

function Test-ControlContext($context, [string]$action) {
    if (-not $context.KnownRoot -or -not $context.FocusKnown) { return 'Unknown foreground or focus; skipped.' }
    if ($context.Changed) { return 'Foreground changed; skipped.' }
    if ($context.Modal -or $context.Password) { return 'Dialog or password field; skipped.' }
    $windows = @('volume_up','volume_down','mute','unmute','switch_window','minimize','maximize','desktop')
    if ($action -in $windows) { return '' }
    if (-not $context.Browser -or -not $context.BrowserUI) { return 'Select a normal Chrome or Edge browser window first.' }
    if ($context.Editable -and (-not $context.TrustedBrowserEdit -or $action -in @('scroll_down','scroll_up'))) {
        return 'An editable field is focused; skipped.'
    }
    return ''
}

function Test-TabClose([int]$total, [int]$selected, [int]$buttons) {
    if ($total -lt 2) { return 'Last tab or unknown tab count; browser kept open.' }
    if ($selected -ne 1 -or $buttons -ne 1) { return 'No unique selected-tab close control; skipped.' }
    return ''
}

function Is-SelectedTab($tab) {
    $pattern=$null
    if ($tab.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern,[ref]$pattern)) { return $pattern.Current.IsSelected }
    $selected=$tab.GetCurrentPropertyValue([System.Windows.Automation.SelectionItemPattern]::IsSelectedProperty,$true)
    if ($selected -is [bool]) { return $selected }
    return $false
}

function Test-YoutubeIdentity([string]$hostName, [string]$path) {
    return ($hostName -in @('www.youtube.com','youtube.com','m.youtube.com') -and $path -match '^/(watch|shorts/[^/]+)$')
}

function Need-FullscreenChange([bool]$current, [string]$action) {
    return (($action -eq 'fullscreen_on' -and -not $current) -or ($action -eq 'fullscreen_off' -and $current))
}

function Fold-Name([string]$value) {
    $result = [Text.StringBuilder]::new()
    foreach ($character in $value.Normalize([Text.NormalizationForm]::FormD).ToLowerInvariant().ToCharArray()) {
        if ([Globalization.CharUnicodeInfo]::GetUnicodeCategory($character) -ne [Globalization.UnicodeCategory]::NonSpacingMark) {
            if ([int]$character -eq 273) { [void]$result.Append('d') } else { [void]$result.Append($character) }
        }
    }
    return $result.ToString()
}

function Outside-Document($element, $root) {
    $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
    for ($i=0; $element -and $i -lt 64; $i++) {
        if ($element.Current.ControlType -eq [System.Windows.Automation.ControlType]::Document) { return $false }
        if ([System.Windows.Automation.Automation]::Compare($element, $root)) { return $true }
        $element = $walker.GetParent($element)
    }
    return $false
}

function Is-Address($element, $root) {
    $name = Fold-Name $element.Current.Name
    return (($element.Current.AutomationId -in @('addressEditBox','omnibox') -or $name -match '^(address and search bar|search or enter web address|thanh dia chi va tim kiem|dia chi va thanh tim kiem)$') -and (Outside-Document $element $root))
}

function Is-FindBox($element, $root) {
    return ((Fold-Name $element.Current.Name) -match '^(find(?: in page)?|search in page|tim(?: (?:tren|trong) trang)?|tim kiem (?:tren|trong) trang)$' -and (Outside-Document $element $root))
}

function Get-ControlContext([IntPtr]$expected) {
    $hwnd = [MeoControlNative]::GetForegroundWindow()
    $windowPid = [uint32]0
    [void][MeoControlNative]::GetWindowThreadProcessId($hwnd, [ref]$windowPid)
    $processName = (Get-Process -Id $windowPid).ProcessName.ToLowerInvariant()
    $className = [Text.StringBuilder]::new(256)
    [void][MeoControlNative]::GetClassName($hwnd, $className, $className.Capacity)
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
    $focus = [System.Windows.Automation.AutomationElement]::FocusedElement
    $ctx = @{
        Hwnd=$hwnd; Root=$root; Focus=$focus; Changed=($hwnd -ne $expected);
        KnownRoot=($processName -in @('chrome','msedge','explorer','code','notepad','notepad++','vlc','firefox','applicationframehost'));
        Browser=($processName -in @('chrome','msedge') -and $className.ToString() -eq 'Chrome_WidgetWin_1');
        FocusKnown=$false; Password=$false; Modal=($className.ToString() -eq '#32770');
        Editable=$false; TrustedBrowserEdit=$false; BrowserUI=$false; Tabs=@(); Address=$null;
        Desktop=($processName -eq 'explorer' -and $className.ToString() -in @('Progman','WorkerW'))
    }
    $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
    $element = $focus
    for ($i=0; $element -and $i -lt 64; $i++) {
        if ($element.Current.IsPassword) { $ctx.Password=$true }
        $typeName = Fold-Name $element.Current.LocalizedControlType
        if ($typeName -match 'dialog|hop thoai' -or $element.Current.ClassName -eq '#32770') { $ctx.Modal=$true }
        $windowPattern = $null
        if ($element.TryGetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern, [ref]$windowPattern) -and $windowPattern.Current.IsModal) { $ctx.Modal=$true }
        if ($element.Current.ControlType -in @([System.Windows.Automation.ControlType]::Edit,[System.Windows.Automation.ControlType]::ComboBox)) { $ctx.Editable=$true }
        if ([System.Windows.Automation.Automation]::Compare($element, $root)) { $ctx.FocusKnown=$true; break }
        $element = $walker.GetParent($element)
    }
    if ($focus) {
        $valuePattern = $null
        if ($focus.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$valuePattern) -and -not $valuePattern.Current.IsReadOnly) { $ctx.Editable=$true }
        $textPattern = $null
        if ($focus.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$textPattern)) {
            $readOnly = $textPattern.DocumentRange.GetAttributeValue([System.Windows.Automation.TextPattern]::IsReadOnlyAttribute)
            if ($readOnly -is [bool] -and -not $readOnly) { $ctx.Editable=$true }
        }
    }
    if ($ctx.Browser -and $ctx.FocusKnown -and -not $ctx.Password -and -not $ctx.Modal) {
        $tabCondition = [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::TabItem)
        $uniqueTabs = @{}
        foreach ($tab in $root.FindAll([System.Windows.Automation.TreeScope]::Descendants,$tabCondition)) {
            if (-not $tab.Current.IsOffscreen -and $tab.Current.IsEnabled -and (Outside-Document $tab $root)) {
                $uniqueTabs[($tab.GetRuntimeId() -join ',')]=$tab
            }
        }
        $ctx.Tabs = @($uniqueTabs.Values)
        $parents=@{}
        foreach($tab in $ctx.Tabs) {
            $parent=$walker.GetParent($tab)
            if($parent){$parents[($parent.GetRuntimeId() -join ',')]=$true}
        }
        # Mixed/stale accessibility trees must not turn one real tab into two.
        if($parents.Count -ne 1){$ctx.Tabs=@()}
        $editCondition = [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::Edit)
        foreach ($edit in $root.FindAll([System.Windows.Automation.TreeScope]::Descendants,$editCondition)) {
            if (Is-Address $edit $root) { $ctx.Address=$edit; break }
        }
        $ctx.BrowserUI=($ctx.Tabs.Count -ge 1 -or $null -ne $ctx.Address)
        $ctx.TrustedBrowserEdit=((Is-Address $focus $root) -or (Is-FindBox $focus $root))
    }
    return $ctx
}

function Assert-Context($context, [string]$action) {
    if ($script:RequestDeadline -and [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() -gt $script:RequestDeadline) { throw 'Control request expired; skipped.' }
    $reason = Test-ControlContext $context $action
    if ($reason) { throw $reason }
    $currentFocus = [System.Windows.Automation.AutomationElement]::FocusedElement
    if (-not [System.Windows.Automation.Automation]::Compare($currentFocus, $context.Focus) -or $currentFocus.Current.IsPassword) { throw 'Focus changed; skipped.' }
    [MeoControlNative]::Check($context.Hwnd)
}

function New-YoutubeButtonCondition {
    # Query known media control names, without reading unrelated account-button labels.
    $names = '["Play (k)","Pause (k)","Full screen (f)","Fullscreen (f)","Exit full screen (f)","Exit fullscreen (f)","Next (SHIFT+n)","Next (Shift + N)","Ph\u00e1t (k)","T\u1ea1m d\u1eebng (k)","To\u00e0n m\u00e0n h\u00ecnh (f)","Tho\u00e1t to\u00e0n m\u00e0n h\u00ecnh (f)","Ti\u1ebfp theo (SHIFT+n)","Video ti\u1ebfp theo (SHIFT+n)"]' | ConvertFrom-Json
    $nameConditions = [System.Windows.Automation.Condition[]]@($names | ForEach-Object {
        [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::NameProperty,[string]$_,[System.Windows.Automation.PropertyConditionFlags]::IgnoreCase)
    })
    return [System.Windows.Automation.AndCondition]::new(
        [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::Button),
        [System.Windows.Automation.OrCondition]::new($nameConditions))
}

function Get-YoutubeState($ctx) {
    if (-not $ctx.Address) { throw 'Cannot identify the player URL; skipped.' }
    $pattern = $null
    if (-not $ctx.Address.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) { throw 'Cannot identify the player URL; skipped.' }
    $value = $pattern.Current.Value
    if ($value -notmatch '^https?://') { $value='https://' + $value }
    $uri = [Uri]$value
    if ($uri.Scheme -ne 'https' -or $uri.UserInfo -or $uri.Port -ne 443 -or -not (Test-YoutubeIdentity $uri.Host $uri.AbsolutePath)) { throw 'Only an identified YouTube player is supported; skipped.' }
    $condition=New-YoutubeButtonCondition
    $result = @{ Play=@(); Pause=@(); Full=@(); ExitFull=@(); Next=@() }
    foreach ($button in $ctx.Root.FindAll([System.Windows.Automation.TreeScope]::Descendants,$condition)) {
        if ($button.Current.IsOffscreen -or -not $button.Current.IsEnabled -or (Outside-Document $button $ctx.Root)) { continue }
        $name = Fold-Name $button.Current.Name
        switch -Regex ($name) {
            '^(play|phat) \(k\)$' { $result.Play += $button }
            '^(pause|tam dung) \(k\)$' { $result.Pause += $button }
            '^(full screen|fullscreen|toan man hinh) \(f\)$' { $result.Full += $button }
            '^(exit full screen|exit fullscreen|thoat toan man hinh) \(f\)$' { $result.ExitFull += $button }
            '^(next|tiep theo|video tiep theo) \(shift\s*\+\s*n\)$' { $result.Next += $button }
        }
    }
    if (($result.Play.Count + $result.Pause.Count) -ne 1) { throw 'No unique YouTube playback control; skipped.' }
    return $result
}

function Invoke-Safe($element, $context, [string]$action) {
    Assert-Context (Get-ControlContext $context.Hwnd) $action
    if ($element.Current.IsOffscreen -or -not $element.Current.IsEnabled) { throw 'Control is no longer visible; skipped.' }
    $pattern = $null
    if (-not $element.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) { throw 'This control does not support Invoke; skipped.' }
    $pattern.Invoke()
}

function Select-VideoOperation($player, [string]$action) {
    if (($player.Play.Count + $player.Pause.Count) -ne 1) { throw 'No unique YouTube playback control; skipped.' }
    switch ($action) {
        'video_pause' { if($player.Pause.Count -eq 1){return 'Pause'}; return 'noop' }
        'video_resume' { if($player.Play.Count -eq 1){return 'Play'}; return 'noop' }
        'video_fullscreen' {
            if($player.Full.Count -eq 1 -and $player.ExitFull.Count -eq 0){return 'Full'}
            if($player.ExitFull.Count -eq 1 -and $player.Full.Count -eq 0){return 'noop'}
            throw 'No unique fullscreen control; skipped.'
        }
        'video_exit_fullscreen' {
            if($player.ExitFull.Count -eq 1 -and $player.Full.Count -eq 0){return 'ExitFull'}
            if($player.Full.Count -eq 1 -and $player.ExitFull.Count -eq 0){return 'noop'}
            throw 'No unique fullscreen control; skipped.'
        }
        'video_next' { if($player.Next.Count -eq 1){return 'Next'}; throw 'No unique next-video control; skipped.' }
        'seek_forward' { return 'SeekForward' }
        'seek_back' { return 'SeekBack' }
        default { throw 'Unsupported video operation; skipped.' }
    }
}

function Select-FullscreenExit([bool]$windowFull, [bool]$browserOwned, [bool]$playerFull) {
    if($playerFull){return 'video'}
    if(-not $windowFull){return 'noop'}
    if($browserOwned){return 'browser'}
    return 'escape'
}

function Send-PlayerSeek($button, $ctx, [string]$action) {
    $button.SetFocus()
    $fresh=Get-ControlContext $ctx.Hwnd
    Assert-Context $fresh $action
    [void](Get-YoutubeState $fresh)
    $key=if($action -eq 'seek_forward'){0x4C}else{0x4A}
    [MeoControlNative]::Chord($ctx.Hwnd,[uint16[]]@($key))
}

function Invoke-VideoControl($ctx, [string]$action) {
    # Read current state immediately before acting, never use a generic play/pause toggle.
    $fresh=Get-ControlContext $ctx.Hwnd
    Assert-Context $fresh $action
    $player=Get-YoutubeState $fresh
    $operation=Select-VideoOperation $player $action
    if($operation -eq 'noop'){return}
    if($operation -in @('SeekForward','SeekBack')) {
        Send-PlayerSeek @($player.Play + $player.Pause)[0] $fresh $action
    } else {
        Invoke-Safe $player[$operation][0] $fresh $action
    }
}

function Invoke-ControlRequest($request) {
try {
    $script:RequestDeadline=0
    if($null -ne $request.deadline_ms) {
        $script:RequestDeadline=[long]$request.deadline_ms
        if([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() -gt $script:RequestDeadline){throw 'Control request expired; skipped.'}
    }
    $owned=$false
    $actions = @('volume_up','volume_down','mute','unmute','switch_window','minimize','maximize','desktop','scroll_down','scroll_up','back','forward','new_tab','next_tab','previous_tab','close_tab','close_youtube','reload','fullscreen_on','fullscreen_off','find','video_pause','video_resume','seek_forward','seek_back','video_fullscreen','video_exit_fullscreen','video_next','inspect')
    if ($request.action -notin $actions) { throw 'Unsupported action; skipped.' }
    if ($request.action -eq 'find' -and (-not $request.text -or $request.text.Length -gt 200 -or $request.text -match '[\x00-\x1f]')) { throw 'Invalid find text; skipped.' }
    $expected = [IntPtr]([long]$request.expected_hwnd)
    $ctx = Get-ControlContext $expected
    $rootIdentity=$ctx.Root.GetRuntimeId() -join ','
    $owned=($request.browser_fullscreen_root -is [string] -and $request.browser_fullscreen_root -eq $rootIdentity)
    if ($request.action -eq 'inspect') {
        [ordered]@{ performed=$false; reason='Read-only context inspection.'; known=$ctx.KnownRoot; focus_known=$ctx.FocusKnown; browser=$ctx.Browser; browser_ui=$ctx.BrowserUI; password=$ctx.Password; modal=$ctx.Modal; editable=$ctx.Editable; trusted_browser_edit=$ctx.TrustedBrowserEdit; tabs=$ctx.Tabs.Count } | ConvertTo-Json -Compress
        return
    }
    Assert-Context $ctx $request.action
    switch ($request.action) {
        { $_ -in @('volume_up','volume_down','mute','unmute') } { [MeoControlNative]::Audio($expected,$_); break }
        'switch_window' { [MeoControlNative]::Chord($expected,[uint16[]]@(0x12,0x09)); break }
        'minimize' { if (-not [MeoControlNative]::ShowWindowAsync($expected,6)) { throw 'Windows could not minimize the window.' }; break }
        'maximize' {
            $pattern=$null
            if(-not $ctx.Root.TryGetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern,[ref]$pattern) -or -not $pattern.Current.CanMaximize){throw 'Cannot maximize this window; skipped.'}
            Assert-Context (Get-ControlContext $expected) $request.action
            $pattern.SetWindowVisualState([System.Windows.Automation.WindowVisualState]::Maximized)
            break
        }
        'desktop' { if (-not $ctx.Desktop) { [MeoControlNative]::Chord($expected,[uint16[]]@(0x5B,0x44)) }; break }
        'scroll_down' { [MeoControlNative]::Chord($expected,[uint16[]]@(0x22)); break }
        'scroll_up' { [MeoControlNative]::Chord($expected,[uint16[]]@(0x21)); break }
        'back' { [MeoControlNative]::Chord($expected,[uint16[]]@(0x12,0x25)); break }
        'forward' { [MeoControlNative]::Chord($expected,[uint16[]]@(0x12,0x27)); break }
        'new_tab' { [MeoControlNative]::Chord($expected,[uint16[]]@(0x11,0x54)); break }
        { $_ -in @('next_tab','previous_tab') } {
            if($ctx.Tabs.Count -lt 2){throw 'Last tab or unknown tab count; browser kept open.'}
            $selected=@($ctx.Tabs | Where-Object {Is-SelectedTab $_})
            if($selected.Count -ne 1){throw 'No unique selected tab; skipped.'}
            Assert-Context (Get-ControlContext $expected) $request.action
            $keys=if($_ -eq 'next_tab'){[uint16[]]@(0x11,0x09)}else{[uint16[]]@(0x11,0x10,0x09)}
            [MeoControlNative]::Chord($expected,$keys)
            break
        }
        'reload' { [MeoControlNative]::Chord($expected,[uint16[]]@(0x74)); break }
        { $_ -in @('close_tab','close_youtube') } {
            if ($ctx.Tabs.Count -lt 2) { throw 'Last tab or unknown tab count; browser kept open.' }
            if ($_ -eq 'close_youtube') { [void](Get-YoutubeState $ctx) }
            $selected = @($ctx.Tabs | Where-Object { Is-SelectedTab $_ })
            if ($selected.Count -ne 1) { throw 'Cannot identify a unique selected tab; skipped.' }
            $condition = [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::Button)
            $buttons = @($selected[0].FindAll([System.Windows.Automation.TreeScope]::Descendants,$condition) | Where-Object { (Fold-Name $_.Current.Name) -match '^(close|close tab|dong|dong tab)$' -and $_.Current.IsEnabled })
            $closeReason = Test-TabClose (Get-ControlContext $expected).Tabs.Count $selected.Count $buttons.Count
            if ($closeReason) { throw $closeReason }
            $fresh=Get-ControlContext $expected
            $currentSelected=@($fresh.Tabs | Where-Object {Is-SelectedTab $_})
            if($currentSelected.Count -ne 1 -or -not [System.Windows.Automation.Automation]::Compare($currentSelected[0],$selected[0])){throw 'Selected tab changed; skipped.'}
            Invoke-Safe $buttons[0] $ctx $request.action
            break
        }
        { $_ -in @('fullscreen_on','fullscreen_off') } {
            $full = [MeoControlNative]::Fullscreen($expected)
            if($_ -eq 'fullscreen_off') {
                $player=$null
                try { $player=Get-YoutubeState $ctx } catch { }
                $exitMode=Select-FullscreenExit $full $owned ($player -and $player.ExitFull.Count -eq 1)
                if($exitMode -eq 'video') {
                    Invoke-VideoControl $ctx 'video_exit_fullscreen'
                    break
                }
                if($exitMode -ne 'noop') {
                    if($exitMode -eq 'browser'){[MeoControlNative]::Chord($expected,[uint16[]]@(0x7A)); $owned=$false}
                    else {
                        # Escape cannot enter fullscreen. Never blindly toggle F11 for an unknown player.
                        [MeoControlNative]::Chord($expected,[uint16[]]@(0x1B))
                        Start-Sleep -Milliseconds 120
                        Assert-Context (Get-ControlContext $expected) $_
                        if([MeoControlNative]::Fullscreen($expected)){throw 'Fullscreen mode unknown; press F11 manually if needed.'}
                    }
                } else {$owned=$false}
            } elseif(-not $full) {
                [MeoControlNative]::Chord($expected,[uint16[]]@(0x7A)); $owned=$true
            }
            break
        }
        'find' {
            [MeoControlNative]::Chord($expected,[uint16[]]@(0x11,0x46))
            Start-Sleep -Milliseconds 150
            $after = Get-ControlContext $expected
            if (-not (Is-FindBox $after.Focus $after.Root)) { throw 'Browser find box not identified; text not entered.' }
            # Chrome can expose only the find bubble while it has focus. The same
            # HWND must still be foreground and the original browser was verified.
            $after.BrowserUI=$ctx.BrowserUI
            Assert-Context $after 'find'
            $valuePattern = $null
            if (-not $after.Focus.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern,[ref]$valuePattern)) { throw 'Find box is not writable; text not entered.' }
            $valuePattern.SetValue([string]$request.text)
            if ($valuePattern.Current.Value -cne [string]$request.text) { throw 'Find text was not accepted by the browser.' }
            $final = Get-ControlContext $expected
            if (Is-FindBox $final.Focus $final.Root) {
                $final.BrowserUI=$ctx.BrowserUI
                Assert-Context $final 'find'
                [MeoControlNative]::Chord($expected,[uint16[]]@(0x1B))
            }
            break
        }
        { $_ -in @('video_pause','video_resume','seek_forward','seek_back','video_fullscreen','video_exit_fullscreen','video_next') } {
            Invoke-VideoControl $ctx $_
            break
        }
    }
    [ordered]@{ performed=$true; reason='Control sent or already in requested state; no TTS.'; browser_fullscreen_owned=[bool]$owned; browser_fullscreen_root=$rootIdentity } | ConvertTo-Json -Compress
} catch {
    [ordered]@{ performed=$false; reason=$_.Exception.Message } | ConvertTo-Json -Compress
}
}

if ($LibraryOnly) { return }
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    Add-Type -Path (Join-Path $PSScriptRoot 'smart_tv_control_native.cs')
} catch {
    [ordered]@{ready=$false;performed=$false;reason='Native host initialization failed.'} | ConvertTo-Json -Compress
    exit 1
}
if($Persistent) {
    [Console]::WriteLine('{"ready":true,"version":"G4.4"}')
    while($null -ne ($line=[Console]::ReadLine())) {
        try {
            $request=$line | ConvertFrom-Json
            Invoke-ControlRequest $request
        } catch {
            [ordered]@{performed=$false;reason='Invalid control request; skipped.'} | ConvertTo-Json -Compress
        }
    }
} else {
    try { Invoke-ControlRequest ([Console]::In.ReadToEnd() | ConvertFrom-Json) }
    catch { [ordered]@{performed=$false;reason='Invalid control request; skipped.'} | ConvertTo-Json -Compress }
}
