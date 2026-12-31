param([string]$Helper)
$ErrorActionPreference='Stop'
. $Helper -LibraryOnly
$script:count=0
function Require([bool]$value,[string]$name){if(-not $value){throw $name};$script:count++}
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Require ((New-YoutubeButtonCondition) -is [System.Windows.Automation.AndCondition]) 'real-uia-query-constructors'
function Player([bool]$playing=$true){
    $result=@{Play=@();Pause=@();Full=@('full');ExitFull=@();Next=@('next')}
    if($playing){$result.Pause=@('pause')}else{$result.Play=@('play')}
    return $result
}
Require ((Select-VideoOperation (Player $true) 'video_pause') -eq 'Pause') 'pause-playing'
Require ((Select-VideoOperation (Player $false) 'video_pause') -eq 'noop') 'pause-paused-no-toggle'
Require ((Select-VideoOperation (Player $false) 'video_resume') -eq 'Play') 'resume-paused'
Require ((Select-VideoOperation (Player $true) 'video_resume') -eq 'noop') 'resume-playing-no-toggle'
Require ((Select-VideoOperation (Player) 'seek_forward') -eq 'SeekForward') 'seek-forward'
Require ((Select-VideoOperation (Player) 'seek_back') -eq 'SeekBack') 'seek-back'
Require ((Select-VideoOperation (Player) 'video_next') -eq 'Next') 'next-button'
Require ((Select-VideoOperation (Player) 'video_fullscreen') -eq 'Full') 'enter-video-fullscreen'
$full=Player;$full.Full=@();$full.ExitFull=@('exit')
Require ((Select-VideoOperation $full 'video_fullscreen') -eq 'noop') 'fullscreen-no-toggle'
Require ((Select-VideoOperation $full 'video_exit_fullscreen') -eq 'ExitFull') 'exit-video-fullscreen'
Require ((Select-VideoOperation (Player) 'video_exit_fullscreen') -eq 'noop') 'exit-windowed-no-toggle'
Require ((Select-FullscreenExit $true $true $true) -eq 'video') 'exit-player-before-browser'
Require ((Select-FullscreenExit $true $true $false) -eq 'browser') 'exit-own-browser-fullscreen'
Require ((Select-FullscreenExit $true $false $false) -eq 'escape') 'unknown-fullscreen-never-toggles-f11'
Require ((Select-FullscreenExit $false $false $false) -eq 'noop') 'windowed-exit-no-toggle'
foreach($case in @('both-playback','no-playback','no-next','two-next','both-fullscreen','no-fullscreen')) {
    $state=Player
    switch($case){
        'both-playback'{$state.Play=@('play')}
        'no-playback'{$state.Pause=@()}
        'no-next'{$state.Next=@()}
        'two-next'{$state.Next=@('next','other')}
        'both-fullscreen'{$state.ExitFull=@('exit')}
        'no-fullscreen'{$state.Full=@()}
    }
    $action=if($case -match 'next'){'video_next'}elseif($case -match 'fullscreen'){'video_fullscreen'}else{'video_pause'}
    $blocked=$false
    try{Select-VideoOperation $state $action | Out-Null}catch{$blocked=$true}
    Require $blocked ('reject-'+$case)
}
# Exercise production dispatch with mocked Windows/UIA operations, never touching the desktop.
$script:operations=[Collections.Generic.List[string]]::new()
$script:state=Player
$script:unsafe=$false
function Get-ControlContext($window){return @{Hwnd=$window}}
function Assert-Context($ctx,$action){if($script:unsafe){throw 'wrong-window'}}
function Get-YoutubeState($ctx){return $script:state}
function Invoke-Safe($element,$ctx,$action){$script:operations.Add([string]$element)}
function Send-PlayerSeek($button,$ctx,$action){$script:operations.Add([string]$action)}
$context=@{Hwnd=123}
Invoke-VideoControl $context 'video_pause'
Require ($script:operations.Count -eq 1 -and $script:operations[0] -eq 'pause') 'dispatch-pause-once'
$script:operations.Clear();$script:state=Player $false
Invoke-VideoControl $context 'video_pause'
Require ($script:operations.Count -eq 0) 'dispatch-paused-keeps-paused'
Invoke-VideoControl $context 'video_resume'
Require ($script:operations.Count -eq 1 -and $script:operations[0] -eq 'play') 'dispatch-resume-once'
$script:operations.Clear()
Invoke-VideoControl $context 'seek_forward';Invoke-VideoControl $context 'seek_back'
Require (($script:operations -join ',') -eq 'seek_forward,seek_back') 'dispatch-seek-directions'
$script:operations.Clear();$script:unsafe=$true;$blocked=$false
try{Invoke-VideoControl $context 'video_resume'}catch{$blocked=$true}
Require ($blocked -and $script:operations.Count -eq 0) 'wrong-window-never-plays'
[ordered]@{passed=$script:count;hardware_actions=$false;video_played=$false} | ConvertTo-Json -Compress
