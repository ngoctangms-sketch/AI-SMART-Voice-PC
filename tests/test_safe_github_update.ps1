#requires -Version 5.1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $root 'check_github_update.ps1')
$realProcess = ${function:Invoke-G5Process}
$realGit = ${function:Invoke-G5Git}
$script:Passed = 0

function Assert-G5Test {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) { throw "Test failed: $Message" }
}

function New-G5Fixture {
    $script:Fixture = @{
        Top = $root; GitDir = (Join-Path $root '.git'); CommonDir = '.git'; Branch = 'main'
        RawUrl = 'https://github.com/ngoctangms-sketch/AI-SMART-TV.git'
        ResolvedUrl = 'https://github.com/ngoctangms-sketch/AI-SMART-TV.git'
        Shallow = 'false'; Status = ''; Head = ('a' * 40); Remote = ('b' * 40)
        Counts = "0`t1"; Diff = "M`tsmart_tv_web.py`nA`tnew_module.py`n"
        FetchExit = 0; FetchTimeout = $false; SnapshotCalls = 0; SnapshotChangeAt = 0
        SnapshotError = ''; MissingGit = $false; FetchCount = 0; StatusAfter = ''
        HeadAfter = ''; BranchAfter = ''; RemoteAfter = ''; RemoteReads = 0
        MissingRemote = $false; DiffExit = 0; ReadTimeout = $false
        Calls = (New-Object 'System.Collections.Generic.List[object]')
    }
}

# All update workflow I/O is replaced by in-memory fixtures. No real Git runs.
function Get-G5GitPath {
    if ($script:Fixture.MissingGit) { Stop-G5Check 'GitUnavailable' 'Git mock unavailable.' }
    'GIT_MOCK_ONLY'
}
function Get-G5RepositorySnapshot {
    param([string]$Root)
    $script:Fixture.SnapshotCalls++
    if ($script:Fixture.SnapshotError) { Stop-G5Check $script:Fixture.SnapshotError 'Mock filesystem is not ready.' }
    if ($script:Fixture.SnapshotChangeAt -and $script:Fixture.SnapshotCalls -ge $script:Fixture.SnapshotChangeAt) { return 'changed' }
    'stable'
}
function Invoke-G5Git {
    param([string]$GitPath, [string]$Root, [string[]]$GitArguments, [int]$TimeoutSeconds)
    Assert-G5Test ($GitPath -eq 'GIT_MOCK_ONLY') 'Real Git must not be used in fixture tests.'
    $script:Fixture.Calls.Add(@($GitArguments))
    $f = $script:Fixture
    $code = 0; $output = ''; $timeout = $false
    if ($f.ReadTimeout) { return [pscustomobject]@{ ExitCode = -1; Out = ''; Err = ''; TimedOut = $true } }
    switch ($GitArguments[0]) {
        'rev-parse' {
            switch ($GitArguments[-1]) {
                '--show-toplevel' { $output = $f.Top }
                '--absolute-git-dir' { $output = $f.GitDir }
                '--git-common-dir' { $output = $f.CommonDir }
                '--is-shallow-repository' { $output = $f.Shallow }
                'HEAD^{commit}' { $output = $f.Head; if ($f.FetchCount -and $f.HeadAfter) { $output = $f.HeadAfter } }
                'refs/remotes/origin/main^{commit}' {
                    $f.RemoteReads++; $output = $f.Remote
                    if ($f.MissingRemote) { $code = 128 }
                    if ($f.RemoteReads -gt 1 -and $f.RemoteAfter) { $output = $f.RemoteAfter }
                }
                default { throw 'Unrecognized mock rev-parse arguments.' }
            }
        }
        'config' { $output = $f.RawUrl }
        'remote' { $output = $f.ResolvedUrl }
        'symbolic-ref' { $output = $f.Branch; if ($f.FetchCount -and $f.BranchAfter) { $output = $f.BranchAfter } }
        'status' { $output = $f.Status; if ($f.FetchCount -and $f.StatusAfter) { $output = $f.StatusAfter } }
        'fetch' {
            $f.FetchCount++; $code = $f.FetchExit; $timeout = $f.FetchTimeout
            Assert-G5Test (($GitArguments -join ' ') -ceq 'fetch --atomic --no-tags --no-recurse-submodules --no-prune --no-prune-tags --refmap= --no-write-commit-graph --no-write-fetch-head --no-auto-maintenance origin refs/heads/main:refs/remotes/origin/main') 'Fetch must be limited and never forced.'
        }
        'rev-list' { $output = $f.Counts }
        'diff' {
            $output = $f.Diff; $code = $f.DiffExit
            Assert-G5Test (($GitArguments -contains '--no-ext-diff') -and ($GitArguments -contains '--no-textconv')) 'Diff must not execute converters.'
        }
        default { throw 'Forbidden or unrecognized Git command in mock.' }
    }
    [pscustomobject]@{ ExitCode = $code; Out = $output; Err = 'PRIVATE_DIAGNOSTIC_FIXTURE'; TimedOut = $timeout }
}

function Test-G5Case {
    param([string]$Name, [scriptblock]$Configure, [string]$ExpectedState, [int]$FetchCount,
          [scriptblock]$Verify = {})
    New-G5Fixture
    & $Configure
    $report = Invoke-G5UpdateCheck -RepositoryPath $root
    Assert-G5Test ($report.State -ceq $ExpectedState) "$Name state: $($report.State)"
    Assert-G5Test ($script:Fixture.FetchCount -eq $FetchCount) "$Name fetch count"
    Assert-G5Test (($report | ConvertTo-Json -Depth 5) -notmatch 'PRIVATE_DIAGNOSTIC_FIXTURE') 'Do not reveal Git stderr.'
    foreach ($call in $script:Fixture.Calls) {
        Assert-G5Test ($call[0] -in @('rev-parse', 'config', 'remote', 'symbolic-ref', 'status', 'fetch', 'rev-list', 'diff')) 'Only read commands and fetch are allowed.'
    }
    & $Verify $report
    $script:Passed++; Write-Output "PASS $Name"
}

Test-G5Case 'remote update and file list' {} 'UpdateAvailable' 1 {
    param($r)
    Assert-G5Test ($r.ExitCode -eq 0 -and $r.Behind -eq 1 -and $r.ChangedFiles.Count -eq 2) 'Update result and changed file names.'
}
Test-G5Case 'up to date' { $script:Fixture.Remote = $script:Fixture.Head; $script:Fixture.Counts = "0`t0" } 'UpToDate' 1 {
    param($r); Assert-G5Test ($r.ChangedFiles.Count -eq 0) 'No changes when equal.'
}
Test-G5Case 'local ahead' { $script:Fixture.Counts = "2`t0" } 'LocalAhead' 1 { param($r); Assert-G5Test ($r.ExitCode -eq 3) 'Ahead exit code.' }
Test-G5Case 'diverged' { $script:Fixture.Counts = "2`t3" } 'Diverged' 1 { param($r); Assert-G5Test ($r.ExitCode -eq 4) 'Diverged exit code.' }
Test-G5Case 'wrong Git top level' { $script:Fixture.Top = Join-Path $root 'other' } 'WrongRepository' 0
Test-G5Case 'external Git directory' { $script:Fixture.GitDir = Join-Path $root 'other' } 'WrongRepository' 0
Test-G5Case 'external common Git directory' { $script:Fixture.CommonDir = Join-Path $root 'other' } 'WrongRepository' 0
Test-G5Case 'wrong raw origin' { $script:Fixture.RawUrl = 'https://github.com/example/other.git' } 'WrongOrigin' 0
Test-G5Case 'rewritten origin' { $script:Fixture.ResolvedUrl = 'https://github.com/example/other.git' } 'WrongOrigin' 0
Test-G5Case 'multiple origins' { $script:Fixture.RawUrl += "`nhttps://github.com/example/other.git" } 'WrongOrigin' 0
Test-G5Case 'SSH origin rejected' { $script:Fixture.RawUrl = 'git@github.com:ngoctangms-sketch/AI-SMART-TV.git' } 'WrongOrigin' 0
Test-G5Case 'wrong branch' { $script:Fixture.Branch = 'feature' } 'WrongBranch' 0
Test-G5Case 'modified local file' { $script:Fixture.Status = ' M example.py' } 'DirtyWorkingTree' 0
Test-G5Case 'untracked local file' { $script:Fixture.Status = '?? example.py' } 'DirtyWorkingTree' 0
Test-G5Case 'Git missing' { $script:Fixture.MissingGit = $true } 'GitUnavailable' 0
Test-G5Case 'shallow clone' { $script:Fixture.Shallow = 'true' } 'ShallowRepository' 0
Test-G5Case 'cloud file unavailable' { $script:Fixture.SnapshotError = 'CloudNotLocal' } 'CloudNotLocal' 0
Test-G5Case 'Git lock present' { $script:Fixture.SnapshotError = 'GitBusy' } 'GitBusy' 0
Test-G5Case 'linked path' { $script:Fixture.SnapshotError = 'LinkedPath' } 'LinkedPath' 0
Test-G5Case 'OneDrive changes before fetch' { $script:Fixture.SnapshotChangeAt = 2 } 'FilesChanging' 0
Test-G5Case 'OneDrive changes during fetch' { $script:Fixture.SnapshotChangeAt = 3 } 'FilesChanging' 1
Test-G5Case 'no Internet or access denied' { $script:Fixture.FetchExit = 128 } 'FetchFailed' 1 {
    param($r); Assert-G5Test ($null -eq $r.RemoteCommit -and $r.ChangedFiles.Count -eq 0) 'Never compare stale remote after failure.'
}
Test-G5Case 'fetch timeout' { $script:Fixture.FetchTimeout = $true } 'FetchTimeout' 1
Test-G5Case 'Git read timeout' { $script:Fixture.ReadTimeout = $true } 'GitTimeout' 0
Test-G5Case 'remote main missing' { $script:Fixture.MissingRemote = $true } 'GitReadFailed' 1
Test-G5Case 'invalid commit' { $script:Fixture.Head = 'invalid' } 'InvalidCommit' 0
Test-G5Case 'invalid comparison' { $script:Fixture.Counts = 'invalid' } 'InvalidComparison' 1
Test-G5Case 'inconsistent comparison' { $script:Fixture.Remote = $script:Fixture.Head } 'InvalidComparison' 1
Test-G5Case 'diff failed' { $script:Fixture.DiffExit = 1 } 'GitReadFailed' 1
Test-G5Case 'changed script names are only data' { $script:Fixture.Diff = "A`tsetup_startup.py`nM`tsetup_fast_boot.py`n" } 'UpdateAvailable' 1 {
    param($r); Assert-G5Test ($r.ChangedFiles.Count -eq 2) 'Changed scripts are listed, never executed.'
}
Test-G5Case 'branch changed during fetch' { $script:Fixture.BranchAfter = 'feature' } 'FilesChanging' 1
Test-G5Case 'HEAD changed during fetch' { $script:Fixture.HeadAfter = 'c' * 40 } 'FilesChanging' 1
Test-G5Case 'remote ref changed during comparison' { $script:Fixture.RemoteAfter = 'c' * 40 } 'FilesChanging' 1
Test-G5Case 'worktree changed during fetch' { $script:Fixture.StatusAfter = ' M example.py' } 'FilesChanging' 1

New-G5Fixture
$wrongPath = Invoke-G5UpdateCheck -RepositoryPath (Join-Path $root 'FaceVision')
Assert-G5Test ($wrongPath.State -eq 'WrongRepository' -and $script:Fixture.Calls.Count -eq 0) 'Reject wrong folder before Git.'
$script:Passed++; Write-Output 'PASS wrong folder'

$oldGitDir = [Environment]::GetEnvironmentVariable('GIT_DIR', 'Process')
try {
    [Environment]::SetEnvironmentVariable('GIT_DIR', (Join-Path $root '.git'), 'Process')
    Test-G5Case 'Git environment override' {} 'GitEnvironmentOverride' 0
}
finally { [Environment]::SetEnvironmentVariable('GIT_DIR', $oldGitDir, 'Process') }

foreach ($mask in @(0x1000, 0x40000, 0x400000)) {
    $item = [pscustomobject]@{ Attributes = $mask; LinkType = '' }
    Assert-G5Test ((Get-G5MetadataIssue $item) -eq 'CloudNotLocal') 'Detect recall/offline attributes.'
}
Assert-G5Test ((Get-G5MetadataIssue ([pscustomobject]@{ Attributes = 0x400; LinkType = '' })) -eq '') 'A local OneDrive reparse point is not a symbolic link.'
Assert-G5Test ((Get-G5MetadataIssue ([pscustomobject]@{ Attributes = 0x400; LinkType = 'Junction' })) -eq 'LinkedPath') 'Reject actual junctions.'
$script:Passed++; Write-Output 'PASS file attribute distinctions'

# Inspect the real Git adapter without starting Git or invoking the network.
function Invoke-G5Process {
    param($Executable, $ArgumentList, $Directory, $TimeoutMilliseconds)
    $script:CapturedGitArguments = $ArgumentList
    [pscustomobject]@{ ExitCode = 0; Out = ''; Err = ''; TimedOut = $false }
}
[void](& $realGit 'fake-git' $root @('fetch') 30)
foreach ($required in @('core.hooksPath=/dev/null', 'core.fsmonitor=false', 'credential.interactive=false',
    'http.sslVerify=true', 'http.followRedirects=false', 'protocol.allow=never', 'protocol.https.allow=always')) {
    Assert-G5Test ($script:CapturedGitArguments -contains $required) 'Git safety options.'
}
$script:Passed++; Write-Output 'PASS Git adapter safety options'
Set-Item -Path Function:\Invoke-G5Process -Value $realProcess

# Only harmless child PowerShell processes are used to test I/O and timeout.
# They never run Git, assistant code, device access or setup scripts.
$shell = (Get-Command powershell.exe -CommandType Application).Source
$child = Invoke-G5Process $shell @('-NoProfile', '-NonInteractive', '-Command',
    "[Console]::Out.Write('hello'); [Console]::Error.Write('diagnostic'); exit 7") $root 10000
Assert-G5Test ($child.ExitCode -eq 7 -and $child.Out -eq 'hello' -and $child.Err -eq 'diagnostic' -and -not $child.TimedOut) 'Capture stdout/stderr and exit code.'
$script:Passed++; Write-Output 'PASS process I/O'
$quotedValue = 'value with spaces, "quotes", and a trailing slash\'
# Test a command literal that the native command-line parser must preserve.
$commandText = "[Console]::Out.Write('$($quotedValue.Replace("'", "''"))')"
$child = Invoke-G5Process $shell @('-NoProfile', '-NonInteractive', '-Command', $commandText) $root 10000
Assert-G5Test ($child.ExitCode -eq 0 -and $child.Out -ceq $quotedValue) 'Preserve native argument quoting.'
$script:Passed++; Write-Output 'PASS native argument quoting'
$child = Invoke-G5Process $shell @('-NoProfile', '-NonInteractive', '-Command', 'Start-Sleep -Seconds 5') $root 100
Assert-G5Test ($child.TimedOut -and $child.ExitCode -eq -1) 'Bound and stop only our timeout helper.'
$script:Passed++; Write-Output 'PASS process timeout'

# CLI regression tests stop at the child-only environment guard, so they cannot
# invoke a real fetch even if the repository becomes clean in a future checkout.
$oldGitDir = [Environment]::GetEnvironmentVariable('GIT_DIR', 'Process')
try {
    [Environment]::SetEnvironmentVariable('GIT_DIR', (Join-Path $root '.git'), 'Process')
    foreach ($explicitPath in @($false, $true)) {
        $arguments = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', (Join-Path $root 'check_github_update.ps1'), '-AsJson')
        if ($explicitPath) { $arguments += @('-RepositoryPath', $root) }
        $child = Invoke-G5Process $shell $arguments $PSScriptRoot 10000
        $cliReport = $child.Out | ConvertFrom-Json
        Assert-G5Test ($child.ExitCode -eq 2 -and $cliReport.State -eq 'GitEnvironmentOverride' -and
            -not $cliReport.FetchSucceeded) 'CLI must resolve its repository and stop before Git.'
        $script:Passed++; Write-Output ("PASS CLI JSON and repository path, explicit={0}" -f $explicitPath)
    }
}
finally { [Environment]::SetEnvironmentVariable('GIT_DIR', $oldGitDir, 'Process') }

Write-Output ("All {0} G5.0 checks passed. No real Git fetch or Windows setup ran." -f $script:Passed)
