param([switch]$LibraryOnly)
$ErrorActionPreference='Stop'
[Console]::InputEncoding=[Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)

function Get-CanonicalExe([string]$path) {
    if (-not $path -or $path -match '[\x00-\x1f"<>|?*]' -or $path -notmatch '^[A-Za-z]:\\[^:]+$' -or [IO.Path]::GetExtension($path) -ine '.exe') { return '' }
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return '' }
    $item=Get-Item -LiteralPath $path
    if($item.Attributes -band [IO.FileAttributes]::ReparsePoint){return ''}
    return $item.FullName
}

function Get-AppIdentity([string]$path) {
    $item=Get-Item -LiteralPath $path
    $version=$item.VersionInfo
    # Cheap PE metadata filter before signature verification / file hashing.
    # Unknown applications must first be added to the owner's explicit vocabulary.
    $product=[string]$version.ProductName
    $relevant=($product -match '(?i)ChatGPT|Gemini|CIMCO|\bNX\b|Unigraphics|Visual Studio|Google Chrome|Microsoft Edge|Zalo|Netflix|VTV.?Go|YouTube|\bOLM\b|VieON|HBO|FPT Play|TV360|Galaxy Play|Autodesk Inventor|UltraViewer|Notepad|C[o\u1ed1]c C[o\u1ed1]c|Zing MP3|VLC media player|Adobe (?:Acrobat|Reader)')
    if(-not $relevant -and $path -notin $script:MappedPaths -and $product -notin $script:OwnerProducts){return $null}
    $signature=[MeoAppsNative]::Signature($path)
    $signer=''
    try {$signer=([Security.Cryptography.X509Certificates.X509Certificate]::CreateFromSignedFile($path)).Subject}catch{}
    return @{path=$item.FullName;product=[string]$version.ProductName;company=[string]$version.CompanyName;
        version=[string]$version.ProductVersion;signature=[string]$signature;signer=$signer;
        sha256=(Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()}
}

function Get-PwaArguments([string]$arguments) {
    $result=@()
    # Parse only two fixed browser switch forms, never execute shortcut argument text.
    $rest=$arguments.Trim()
    while($rest) {
        if($rest -match '^--app-id=([a-p]{32})(?:\s+|$)') {$result+=('--app-id='+$Matches[1]);$rest=$rest.Substring($Matches[0].Length);continue}
        if($rest -match '^--profile-directory=(?:"(Default|Profile \d+)"|(Default|Profile\s+\d+))(?:\s+|$)') {
            $profile=if($Matches[1]){$Matches[1]}else{$Matches[2]}
            $result+=('--profile-directory='+$profile);$rest=$rest.Substring($Matches[0].Length);continue
        }
        return $null
    }
    return ,$result
}

function Get-PwaOrigin([string]$exe,$argsList) {
    $base=if([IO.Path]::GetFileName($exe) -match '^chrome(?:_proxy)?\.exe$'){
        Join-Path $env:LOCALAPPDATA 'Google\Chrome\User Data'
    }elseif([IO.Path]::GetFileName($exe) -match '^msedge(?:_proxy)?\.exe$'){
        Join-Path $env:LOCALAPPDATA 'Microsoft\Edge\User Data'
    }else{return ''}
    $appIds=@($argsList | Where-Object {$_ -match '^--app-id=[a-p]{32}$'})
    $profiles=@($argsList | Where-Object {$_ -match '^--profile-directory=(Default|Profile \d+)$'})
    if($appIds.Count -ne 1 -or $profiles.Count -gt 1){return ''}
    $appId=$appIds[0].Substring(9)
    $profile=if($profiles.Count){$profiles[0].Substring(20)}else{'Default'}
    $root=Join-Path (Join-Path $base $profile) ('Web Applications\_crx_'+$appId)
    if(-not (Test-Path -LiteralPath $root -PathType Container)){return ''}
    # Manifest format is browser-version dependent. Missing proof means no PWA recognition.
    foreach($file in @(Get-ChildItem -LiteralPath $root -File -Filter '*manifest*.json' -Recurse -Depth 2 | Select-Object -First 16)) {
        if($file.Length -gt 262144){continue}
        try {
            $manifest=Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
            $uri=[Uri][string]$manifest.start_url
            if($uri.Scheme -eq 'https' -and -not $uri.UserInfo -and $uri.Port -eq 443 -and $uri.Host -in @('chatgpt.com','gemini.google.com','www.youtube.com','olm.vn','www.netflix.com','vtvgo.vn','vieon.vn','www.hbomax.com','fptplay.vn','tv360.vn','galaxyplay.vn','chat.zalo.me')){
                $origin=$uri.GetLeftPart([UriPartial]::Authority)
                if($uri.Host -in @('chatgpt.com','gemini.google.com','chat.zalo.me')){$origin+='/'}
                return $origin
            }
        }catch{}
    }
    return ''
}

function Get-ApplicationInventory($mappings) {
    $rows=[Collections.Generic.List[object]]::new()
    $errors=[Collections.Generic.List[string]]::new()
    $limitedApps=[Collections.Generic.List[string]]::new()
    $identity=@{}
    $script:MappedPaths=@($mappings | ForEach-Object {[string]$_.path})
    $roots=@($env:ProgramFiles,${env:ProgramFiles(x86)},(Join-Path $env:LOCALAPPDATA 'Programs'),
        (Join-Path $env:LOCALAPPDATA 'Google'),(Join-Path $env:LOCALAPPDATA 'Microsoft'),(Join-Path $env:LOCALAPPDATA 'ZaloPC'),$env:WINDIR) | Where-Object {$_ -and (Test-Path -LiteralPath $_)}
    function Add-Candidate([string]$name,[string]$path,[string]$source,[string]$aumid='',[bool]$packageVerified=$false,$argsList=@(),[string]$origin='') {
        if($rows.Count -ge 1500){return}
        $path=Get-CanonicalExe $path
        if(-not $path){return}
        try {
            if(-not $identity.ContainsKey($path)){$identity[$path]=Get-AppIdentity $path}
            if(-not $identity[$path]){return}
            $row=$identity[$path].Clone();$row.name=$name;$row.source=$source;$row.aumid=$aumid
            $row.package_verified=$packageVerified;$row.args=@($argsList);$row.origin=$origin;$row.pwa_manifest_verified=[bool]$origin
            $rows.Add($row)
        }catch{$errors.Add('IDENTITY_UNAVAILABLE')}
    }
    try {
        $start=@(Get-StartApps -ErrorAction Stop | Select-Object -First 1501)
        if($start.Count -gt 1500){$errors.Add('START_APPS_LIMIT');$start=@($start | Select-Object -First 1500)}
        $packages=@(Get-AppxPackage -ErrorAction Stop | Where-Object {-not $_.IsFramework -and -not $_.IsResourcePackage})
        foreach($package in $packages) {
            if(-not $package.InstallLocation){continue}
            $roots+=$package.InstallLocation
            try {
                $manifest=$package | Get-AppxPackageManifest -ErrorAction Stop
                foreach($app in @($manifest.Package.Applications.Application)) {
                    $aumid=$package.PackageFamilyName+'!'+$app.Id
                    $entry=@($start | Where-Object {$_.AppId -ceq $aumid})
                    if($entry.Count -ne 1 -or -not $app.Executable -or $app.Executable -match '\$|%'){continue}
                    $path=[IO.Path]::GetFullPath((Join-Path $package.InstallLocation $app.Executable))
                    if(-not $path.StartsWith($package.InstallLocation.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase)){continue}
                    Add-Candidate $entry[0].Name $path 'start_apps' $aumid $true
                    if($rows.Count -and $rows[$rows.Count-1].aumid -ceq $aumid){
                        $row=$rows[$rows.Count-1]
                        $row.package_family=[string]$package.PackageFamilyName
                        $row.package_store_trusted=([int]$package.SignatureKind -eq 3 -and [int]$package.Status -eq 0 -and -not $package.IsDevelopmentMode)
                    }
                }
            } catch { $errors.Add('PACKAGE_MANIFEST_UNAVAILABLE') }
        }
    }catch{$errors.Add('REGISTERED_APPS_UNAVAILABLE')}
    $menus=@([Environment]::GetFolderPath('Programs'),[Environment]::GetFolderPath('CommonPrograms'),
        [Environment]::GetFolderPath('DesktopDirectory'),[Environment]::GetFolderPath('CommonDesktopDirectory')) | Select-Object -Unique
    $shell=New-Object -ComObject WScript.Shell
    try {
        foreach($menu in $menus) {
            if(-not $menu -or -not (Test-Path -LiteralPath $menu)){continue}
            $shortcuts=@(Get-ChildItem -LiteralPath $menu -Filter '*.lnk' -File -Recurse -Depth 5 -ErrorAction Stop | Select-Object -First 1001)
            if($shortcuts.Count -gt 1000){$errors.Add('SHORTCUT_LIMIT');continue}
            foreach($file in $shortcuts){
                try {
                    $link=$shell.CreateShortcut($file.FullName)
                    $target=[string]$link.TargetPath
                    $arguments=[string]$link.Arguments
                    if(-not $arguments.Trim()){Add-Candidate $file.BaseName $target 'start_menu'}
                    else {
                        $argsList=Get-PwaArguments $arguments
                        if($argsList){
                            $origin=Get-PwaOrigin $target $argsList
                            if($origin){Add-Candidate $file.BaseName $target 'start_menu' '' $false $argsList $origin}
                        }
                    }
                }catch{$errors.Add('SHORTCUT_UNAVAILABLE')}
            }
        }
    }catch{$errors.Add('START_MENU_UNAVAILABLE')}
    finally{[void][Runtime.InteropServices.Marshal]::ReleaseComObject($shell)}
    foreach($registry in @('HKCU:\Software\Microsoft\Windows\CurrentVersion\App Paths','HKLM:\Software\Microsoft\Windows\CurrentVersion\App Paths','HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths')) {
        if(-not (Test-Path -LiteralPath $registry)){continue}
        try {
            $entries=@(Get-ChildItem -LiteralPath $registry | Select-Object -First 257)
            if($entries.Count -gt 256){$errors.Add('APP_PATHS_LIMIT');$entries=@($entries | Select-Object -First 256)}
            foreach($entry in $entries) {
                $value=$entry.GetValue('')
                if($value -is [string]){Add-Candidate $entry.PSChildName $value.Trim('"') 'app_paths'}
            }
        }catch{$errors.Add('APP_PATHS_UNAVAILABLE')}
    }
    # Bounded discovery only in recognized installation subdirectories; never the whole disk.
    $knownRoots=@()
    foreach($base in @($env:ProgramFiles,${env:ProgramFiles(x86)},(Join-Path $env:LOCALAPPDATA 'Programs'))){
        if(-not $base -or -not (Test-Path -LiteralPath $base)){continue}
        $knownRoots+=@(Get-ChildItem -LiteralPath $base -Directory | Where-Object {$_.Name -match '^(CIMCO(?:\s.*)?|Siemens|Siemens NX.*|NX\s*\d+|Microsoft VS Code|Microsoft Visual Studio|Google|Microsoft Edge|Zalo)$'} | Select-Object -First 24)
    }
    $count=0
    foreach($directory in $knownRoots){
        $files=@(Get-ChildItem -LiteralPath $directory.FullName -Filter '*.exe' -File -Recurse -Depth 3 -ErrorAction SilentlyContinue | Select-Object -First 301)
        if($files.Count -gt 300){
            $errors.Add('DIRECTORY_LIMIT');$files=@($files | Select-Object -First 300)
            switch -Regex ($directory.Name){
                '^(Siemens|NX)' {$limitedApps.Add('nx');break}
                '^CIMCO' {$limitedApps.Add('cimco');$limitedApps.Add('cimco_edit');break}
                '^Microsoft Visual Studio' {$limitedApps.Add('visualstudio');break}
                '^Microsoft VS Code' {$limitedApps.Add('vscode');break}
                '^Google' {$limitedApps.Add('chrome');$limitedApps.Add('gemini');break}
                '^Zalo' {$limitedApps.Add('zalo');break}
                default {$limitedApps.Add('*')}
            }
        }
        foreach($file in $files) {
            if($file.Name -notmatch '^(?:CIMCO.*|ugraf|nx|Code|devenv|chrome|msedge|Zalo)\.exe$'){continue}
            if($count++ -gt 100){$errors.Add('DIRECTORY_LIMIT');$limitedApps.Add('*');break}
            Add-Candidate $file.BaseName $file.FullName 'known_directory'
        }
    }
    foreach($mapping in @($mappings | Select-Object -First 40)){
        if($mapping.sha256 -match '^[0-9a-f]{64}$'){Add-Candidate ([string]$mapping.app) ([string]$mapping.path) 'owner_mapping'}
    }
    $incomplete=@()
    if($errors.Count -or $rows.Count -ge 1500){
        if(@($errors | Where-Object {$_ -ne 'DIRECTORY_LIMIT'}).Count -or -not $limitedApps.Count -or $rows.Count -ge 1500){$incomplete=@('*')}
        else{$incomplete=@($limitedApps.ToArray() | Select-Object -Unique)}
    }
    return @{candidates=@($rows.ToArray());approved_roots=@($roots | Select-Object -Unique);
        complete=($errors.Count -eq 0 -and $rows.Count -lt 1500);incomplete_apps=@($incomplete);errors=@($errors.ToArray() | Select-Object -Unique)}
}

function Test-CurrentFocus([long]$expected=0) {
    $hwnd=[MeoAppsNative]::GetForegroundWindow()
    if($hwnd -eq [IntPtr]::Zero -or ($expected -ne 0 -and $hwnd.ToInt64() -ne $expected)){return $false}
    $focusPid=[uint32]0
    [void][MeoAppsNative]::GetWindowThreadProcessId($hwnd,[ref]$focusPid)
    $process=Get-Process -Id $focusPid
    if($process.ProcessName -notin @('chrome','msedge','explorer','Code','notepad','notepad++','ChatGPT','ChatGPT Classic','ugraf','CIMCOEdit','devenv','Zalo','ApplicationFrameHost')){return $false}
    $currentPath=Get-CanonicalExe $process.Path
    if(-not $currentPath -or [MeoAppsNative]::Signature($currentPath) -ne 'Valid'){
        $family=[MeoAppsNative]::AppId($focusPid).Split('!')[0]
        if($family -cne 'OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0'){return $false}
        $package=@(Get-AppxPackage | Where-Object {$_.PackageFamilyName -ceq $family -and [int]$_.SignatureKind -eq 3 -and [int]$_.Status -eq 0 -and -not $_.IsDevelopmentMode})
        if($package.Count -ne 1 -or -not $currentPath.StartsWith($package[0].InstallLocation.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase)){return $false}
    }
    $root=[System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
    $focus=[System.Windows.Automation.AutomationElement]::FocusedElement
    $walker=[System.Windows.Automation.TreeWalker]::ControlViewWalker
    for($i=0;$focus -and $i -lt 64;$i++){
        if($focus.Current.IsPassword -or $focus.Current.ClassName -eq '#32770'){return $false}
        $pattern=$null
        if($focus.TryGetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern,[ref]$pattern) -and $pattern.Current.IsModal){return $false}
        if([System.Windows.Automation.Automation]::Compare($focus,$root)){return $true}
        $focus=$walker.GetParent($focus)
    }
    return $false
}

function Test-FreshCandidate($candidate) {
    $path=Get-CanonicalExe ([string]$candidate.path)
    if(-not $path -or $candidate.sha256 -notmatch '^[0-9a-f]{64}$' -or (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -cne $candidate.sha256){throw 'Candidate changed'}
    if([IO.Path]::GetFileName($path) -in @('cmd.exe','powershell.exe','pwsh.exe','wscript.exe','cscript.exe','mshta.exe','rundll32.exe','python.exe','pythonw.exe','explorer.exe')){throw 'Unsafe target'}
    if($candidate.aumid -and $candidate.aumid -notmatch '^[A-Za-z0-9_.-]+_[A-Za-z0-9]+![A-Za-z0-9_.-]+$'){throw 'Invalid app ID'}
    if($candidate.aumid){
        $family=$candidate.aumid.Split('!')[0]
        $packages=@(Get-AppxPackage | Where-Object {$_.PackageFamilyName -ceq $family -and [int]$_.Status -eq 0 -and -not $_.IsDevelopmentMode})
        if($packages.Count -ne 1 -or -not $path.StartsWith($packages[0].InstallLocation.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase)){throw 'Package registration changed'}
    }
    if(@($candidate.args).Count){
        foreach($arg in $candidate.args){if($arg -notmatch '^--(?:app-id=[a-p]{32}|profile-directory=(Default|Profile \d+))$'){throw 'Invalid PWA arguments'}}
        if((Get-PwaOrigin $path $candidate.args) -cne $candidate.origin){throw 'PWA registration changed'}
    }
    return $path
}

function Focus-Application($candidate,[long]$expected) {
    $path=Test-FreshCandidate $candidate
    if(-not (Test-CurrentFocus $expected)){return @{status='UNSAFE_FOCUS';confirmed=$false}}
    $matchesList=@();$uncertainPwa=$false
    foreach($handle in [MeoAppsNative]::Windows()) {
        $hwnd=[IntPtr]$handle;$windowPid=[uint32]0
        [void][MeoAppsNative]::GetWindowThreadProcessId($hwnd,[ref]$windowPid)
        try {
            $process=Get-Process -Id $windowPid -ErrorAction Stop
            $actual=$process.Path
            if($candidate.origin){
                $browserPath=$path -replace '(?i)_proxy\.exe$','.exe'
                if($actual -ine $browserPath -and $actual -ine $path){continue}
                $uncertainPwa=$true
            }elseif($actual -ine $path){continue}
            if($candidate.aumid -and [MeoAppsNative]::AppId($windowPid) -cne $candidate.aumid){continue}
            if($candidate.origin){
                # PWA windows must be a dedicated browser process with the exact registered app-id.
                # A normal browser tab or a title containing "Gemini" is never enough.
                $command=(Get-CimInstance Win32_Process -Filter "ProcessId=$windowPid").CommandLine
                $appArg=@($candidate.args | Where-Object {$_ -like '--app-id=*'})[0]
                if(-not $command -or $command -notmatch ('(?:^|\s)'+[regex]::Escape($appArg)+'(?:\s|$)')){continue}
            }
            $matchesList+=$hwnd
        }catch{}
    }
    if(-not $matchesList.Count){return @{status=$(if($uncertainPwa){'PWA_WINDOW_UNVERIFIED'}else{'NO_WINDOW'});confirmed=$false}}
    $foreground=[MeoAppsNative]::GetForegroundWindow()
    if($foreground -in $matchesList){return @{status='FOCUSED';confirmed=$true}}
    if($matchesList.Count -gt 1){return @{status='MULTIPLE_WINDOWS';confirmed=$false}}
    $target=$matchesList[0]
    $root=[System.Windows.Automation.AutomationElement]::FromHandle($target)
    $pattern=$null
    if(-not $root.Current.IsEnabled -or $root.Current.ClassName -eq '#32770' -or ($root.TryGetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern,[ref]$pattern) -and $pattern.Current.IsModal)){return @{status='DIALOG';confirmed=$false}}
    $passwords=$root.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::IsPasswordProperty,$true))
    foreach($field in $passwords){if(-not $field.Current.IsOffscreen -and $field.Current.IsEnabled){return @{status='PASSWORD';confirmed=$false}}}
    if(-not (Test-CurrentFocus $expected)){return @{status='FOCUS_CHANGED';confirmed=$false}}
    if([MeoAppsNative]::IsIconic($target)){[void][MeoAppsNative]::ShowWindowAsync($target,9)}
    [void][MeoAppsNative]::SetForegroundWindow($target)
    Start-Sleep -Milliseconds 120
    $confirmed=([MeoAppsNative]::GetForegroundWindow() -eq $target)
    return @{status=$(if($confirmed){'FOCUSED'}else{'FOCUS_FAILED'});confirmed=$confirmed}
}

if($LibraryOnly){return}
try {
    $request=[Console]::In.ReadToEnd() | ConvertFrom-Json
    switch($request.action){
        'discover' {Add-Type -Path (Join-Path $PSScriptRoot 'smart_tv_app_native.cs');$script:OwnerProducts=@($request.owner_products);Get-ApplicationInventory $request.mappings | ConvertTo-Json -Depth 8 -Compress;break}
        'focus' {
            Add-Type -AssemblyName UIAutomationClient;Add-Type -AssemblyName UIAutomationTypes
            Add-Type -Path (Join-Path $PSScriptRoot 'smart_tv_app_native.cs')
            Focus-Application $request.candidate ([long]$request.expected) | ConvertTo-Json -Compress;break
        }
        'launch' {
            $candidate=$request.candidate;$path=Test-FreshCandidate $candidate
            $info=[Diagnostics.ProcessStartInfo]::new()
            if($candidate.aumid){
                # Use registered Shell activation, never guess an AUMID or execute shortcut arguments.
                $info.FileName='shell:AppsFolder\'+$candidate.aumid;$info.UseShellExecute=$true
            }else{
                $info.FileName=$path;$info.UseShellExecute=$false;$info.WorkingDirectory=[IO.Path]::GetDirectoryName($path)
                # Every value is a fixed verified PWA switch. No shell, files, URLs or speech-derived flags.
                $info.Arguments=(@($candidate.args | ForEach-Object {'"'+$_+'"'}) -join ' ')
            }
            [void][Diagnostics.Process]::Start($info)
            @{requested=$true;confirmed=$false} | ConvertTo-Json -Compress;break
        }
        default {throw 'Unsupported operation'}
    }
}catch{
    @{status='ERROR';requested=$false;confirmed=$false;error='APP_HOST_ERROR'} | ConvertTo-Json -Compress
    exit 1
}
