param([switch]$Check, [switch]$TraceRouting, [switch]$Desktop, [switch]$Settings)
$ErrorActionPreference = 'Stop'
$pythonCandidate = Join-Path $env:LOCALAPPDATA 'Python\pythoncore-3.14-64\python.exe'
if (-not (Test-Path -LiteralPath $pythonCandidate -PathType Leaf)) {
    throw 'Không tìm thấy Python đã dùng cho dự án. Xem README.md; không tự cài đặt.'
}
$launcherArguments = @('-B', '-u', '-X', 'utf8', (Join-Path $PSScriptRoot 'run_ai_pc.py'))
if ($Check) { $launcherArguments += '--check' }
elseif ($Desktop -or $Settings) { $launcherArguments += '--desktop' }
if ($TraceRouting) { $launcherArguments += '--trace-routing' }
& $pythonCandidate @launcherArguments
exit $LASTEXITCODE
