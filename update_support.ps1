#requires -Version 5.1
. (Join-Path $PSScriptRoot 'check_github_update.ps1')

function Get-G5PythonPath {
    param([string]$Preferred)
    $candidates = @()
    if ($Preferred) { $candidates += $Preferred }
    $found = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { $candidates += $found.Source }
    $base = Join-Path $env:LOCALAPPDATA 'Python'
    if (Test-Path -LiteralPath $base) {
        $candidates += @(Get-ChildItem -LiteralPath $base -Directory | Sort-Object Name -Descending | ForEach-Object { Join-Path $_.FullName 'python.exe' })
    }
    foreach ($candidate in $candidates) {
        if ($candidate -like '*\Microsoft\WindowsApps\*') { continue }
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    throw 'PythonUnavailable: chỉ dùng Python đã cài; không tự cài thư viện.'
}

function Enter-G5Operation {
    param([string]$Root)
    $state = Join-Path $Root '.update-state'
    if (-not (Test-Path -LiteralPath $state)) { [void][IO.Directory]::CreateDirectory($state) }
    if (Get-G5MetadataIssue (Get-Item -Force -LiteralPath $state)) { throw 'UpdateStateNotLocal' }
    [IO.File]::Open((Join-Path $state 'operation.lock'), [IO.FileMode]::OpenOrCreate,
        [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
}

function Invoke-G5Engine {
    param([string]$Root, [string]$Python, [string[]]$EngineArguments)
    $result = Invoke-G5Process $Python (@('-B', (Join-Path $Root 'safe_update_engine.py')) + $EngineArguments) $Root 120000
    if ($result.TimedOut) { throw 'EngineTimeout: không suy đoán triển khai thành công; giữ backup và kiểm tra thủ công.' }
    $report = $result.Out | ConvertFrom-Json
    if ($result.ExitCode -ne 0) { throw ('DeploymentStopped: ' + $report.code) }
    $report
}

function Test-G5CandidateSyntax {
    param([string]$Candidate)
    $tokens = $null; $errors = $null
    [void][Management.Automation.Language.Parser]::ParseFile((Join-Path $Candidate 'smart_tv_control_host.ps1'), [ref]$tokens, [ref]$errors)
    if (@($errors).Count) { throw 'CandidatePowerShellSyntaxFailed' }
    $compiler = Join-Path ([Environment]::GetFolderPath('Windows')) 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    if (-not (Test-Path -LiteralPath $compiler)) { throw 'CSharpCompilerUnavailable: không bỏ qua kiểm tra.' }
    $output = Join-Path $Candidate 'syntax-check.dll'
    if (Test-Path -LiteralPath $output) { throw 'CandidateCheckOutputAlreadyExists' }
    $compiled = Invoke-G5Process $compiler @('/nologo', '/target:library', ('/out:' + $output),
        (Join-Path $Candidate 'smart_tv_control_native.cs')) $Candidate 30000
    if ($compiled.TimedOut -or $compiled.ExitCode -ne 0) { throw 'CandidateCSharpSyntaxFailed' }
    # Compile only; never load this DLL or call native functions.
}

function Test-G5TrustedSuite {
    param([string]$Root, [string]$Python)
    $shell = Join-Path ([Environment]::SystemDirectory) 'WindowsPowerShell\v1.0\powershell.exe'
    $ps = Invoke-G5Process $shell @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
        '-File', (Join-Path $Root 'tests\test_safe_github_update.ps1')) $Root 60000
    if ($ps.TimedOut -or $ps.ExitCode -ne 0) { throw 'TrustedPowerShellTestsFailed' }
    $py = Invoke-G5Process $Python @('-B', '-m', 'unittest', '-v',
        'test_repository_preparation', 'tests.test_safe_update_engine') $Root 60000
    if ($py.TimedOut -or $py.ExitCode -ne 0) { throw 'TrustedPythonTestsFailed' }
}
