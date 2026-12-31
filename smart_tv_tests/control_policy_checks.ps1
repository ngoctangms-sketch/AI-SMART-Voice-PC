param([Parameter(Mandatory=$true)][string]$Helper)
$ErrorActionPreference='Stop'
. $Helper -LibraryOnly
$base = @{KnownRoot=$true;FocusKnown=$true;Changed=$false;Modal=$false;Password=$false;Browser=$true;BrowserUI=$true;Editable=$false;TrustedBrowserEdit=$false}
$count=0
function Require([bool]$condition,[string]$label) { if(-not $condition){throw ('Policy failed: '+$label)}; $script:count++ }
Require (-not (Test-ControlContext $base 'new_tab')) 'normal-browser'
foreach($field in @('KnownRoot','FocusKnown','Browser','BrowserUI')) {
    $case=$base.Clone();$case[$field]=$false
    Require ([bool](Test-ControlContext $case 'new_tab')) ('block-'+$field)
}
foreach($field in @('Changed','Modal','Password','Editable')) {
    $case=$base.Clone();$case[$field]=$true
    Require ([bool](Test-ControlContext $case 'new_tab')) ('block-'+$field)
}
$case=$base.Clone();$case.Browser=$false;$case.BrowserUI=$false
Require (-not (Test-ControlContext $case 'volume_up')) 'windows-volume-without-browser'
Require (-not (Test-ControlContext $case 'maximize')) 'new-maximize-policy'
Require ([bool](Test-ControlContext $case 'next_tab')) 'tab-next-needs-browser'
Require ([bool](Test-ControlContext $case 'previous_tab')) 'tab-previous-needs-browser'
$case.Password=$true
Require ([bool](Test-ControlContext $case 'unmute')) 'password-blocks-audio-too'
$case=$base.Clone();$case.Editable=$true;$case.TrustedBrowserEdit=$true
Require (-not (Test-ControlContext $case 'close_tab')) 'trusted-address-field-close'
Require ([bool](Test-ControlContext $case 'scroll_down')) 'no-scroll-in-address-field'
Require ([bool](Test-TabClose 1 1 1)) 'last-tab-kept'
Require ([bool](Test-TabClose 0 0 0)) 'unknown-tabs-kept'
Require ([bool](Test-TabClose 2 0 1)) 'no-selected-tab'
Require ([bool](Test-TabClose 2 1 2)) 'ambiguous-close-button'
Require (-not (Test-TabClose 2 1 1)) 'safe-tab-close'
Require (Test-YoutubeIdentity 'www.youtube.com' '/watch') 'youtube-watch'
Require (Test-YoutubeIdentity 'youtube.com' '/shorts/test') 'youtube-shorts'
foreach($hostName in @('netflix.com','youtube.com.evil.example','example.org','www.youtube-nocookie.com')) {
    Require (-not (Test-YoutubeIdentity $hostName '/watch')) ('reject-player-'+$hostName)
}
Require (-not (Test-YoutubeIdentity 'youtube.com' '/results')) 'youtube-search-is-not-player'
Require (Need-FullscreenChange $false 'fullscreen_on') 'enter-fullscreen'
Require (-not (Need-FullscreenChange $true 'fullscreen_on')) 'fullscreen-on-idempotent'
Require (Need-FullscreenChange $true 'fullscreen_off') 'exit-fullscreen'
Require (-not (Need-FullscreenChange $false 'fullscreen_off')) 'fullscreen-off-idempotent'
Add-Type -Path (Join-Path (Split-Path -Parent $Helper) 'smart_tv_control_native.cs')
$guardWorked=$false
try { [MeoControlNative]::Chord([IntPtr]::Zero,[uint16[]]@(0x11,0x54)) } catch { $guardWorked=($_.Exception.Message -match 'Foreground changed') }
Require $guardWorked 'native-shortcut-binding-and-zero-window-guard'
[ordered]@{passed=$count;hardware_actions=$false} | ConvertTo-Json -Compress
