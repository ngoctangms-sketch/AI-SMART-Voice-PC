# Managed per-player volume; never reads credentials or changes Windows master volume.
$ErrorActionPreference='Stop'
try {
    $path=$env:SMART_TV_AUDIO_FILE
    $gain=[double]::Parse($env:SMART_TV_PLAYER_GAIN,[Globalization.CultureInfo]::InvariantCulture)
    $maximum=[double]::Parse($env:SMART_TV_PLAYER_SECONDS,[Globalization.CultureInfo]::InvariantCulture)
    if($gain -lt 0 -or $gain -gt 1 -or $maximum -lt 5 -or $maximum -gt 300){exit 4}
    if(-not [IO.Path]::IsPathRooted($path) -or -not (Test-Path -LiteralPath $path -PathType Leaf)){exit 5}
    Add-Type -AssemblyName PresentationCore
    Add-Type -AssemblyName WindowsBase
    $player=[System.Windows.Media.MediaPlayer]::new()
    $player.Volume=$gain
    $player.SpeedRatio=1.0
    $script:mediaFailed=$false
    $player.add_MediaFailed({$script:mediaFailed=$true})
    function Pump-Media {
        $frame=[System.Windows.Threading.DispatcherFrame]::new()
        $timer=[System.Windows.Threading.DispatcherTimer]::new()
        $timer.Interval=[TimeSpan]::FromMilliseconds(40)
        $timer.add_Tick({$frame.Continue=$false})
        $timer.Start()
        try{[System.Windows.Threading.Dispatcher]::PushFrame($frame)}finally{$timer.Stop()}
    }
    try {
        $player.Open([Uri]::new($path))
        $watch=[Diagnostics.Stopwatch]::StartNew()
        while(-not $player.NaturalDuration.HasTimeSpan -and -not $script:mediaFailed -and $watch.Elapsed.TotalSeconds -lt 8){Pump-Media}
        if($script:mediaFailed -or -not $player.NaturalDuration.HasTimeSpan -or -not $player.HasAudio){exit 2}
        $duration=$player.NaturalDuration.TimeSpan.TotalSeconds
        if($duration -le 0 -or $duration -gt $maximum){exit 6}
        $player.Play();$watch.Restart();$advanced=$false
        while($watch.Elapsed.TotalSeconds -lt ($duration+0.25)){
            Pump-Media
            if($script:mediaFailed){exit 3}
            if($player.Position.TotalSeconds -gt 0.05){$advanced=$true}
        }
        if(-not $advanced){exit 7}
    } finally {$player.Close()}
    exit 0
}catch{exit 1}
