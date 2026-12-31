param([Parameter(Mandatory=$true)][string]$Helper)
$ErrorActionPreference='Stop'
$errors=$null;$tokens=$null
[void][System.Management.Automation.Language.Parser]::ParseFile($Helper,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Application host syntax invalid'}
. $Helper -LibraryOnly
Add-Type -Path (Join-Path (Split-Path -Parent $Helper) 'smart_tv_app_native.cs')
$count=0
function Require([bool]$condition){if(-not $condition){throw 'Application policy assertion failed'};$script:count++}
Require (-not (Get-CanonicalExe 'https://evil.example/app.exe'))
Require (-not (Get-CanonicalExe '\\server\share\Code.exe'))
Require (-not (Get-CanonicalExe 'C:\not-present\Code.exe'))
Require (-not (Get-CanonicalExe 'C:\path\app.exe & calc'))
Require (-not (Get-PwaArguments '--app=https://evil.example'))
Require (-not (Get-PwaArguments '--load-extension=C:\evil'))
Require (-not (Get-PwaArguments '--app-id=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa & calc'))
$valid=Get-PwaArguments '--profile-directory="Profile 2" --app-id=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
Require ($valid.Count -eq 2)
Require ($valid[0] -ceq '--profile-directory=Profile 2')
Require ([MeoAppsNative]::AppId(0) -ceq '')
[ordered]@{passed=$count;hardware_actions=$false;syntax_valid=$true;native_compiled=$true} | ConvertTo-Json -Compress
