#requires -Version 5.1
[CmdletBinding()]
param(
    [string]$RepositoryPath,
    [ValidateRange(5, 120)][int]$TimeoutSeconds = 30,
    [switch]$AsJson
)

function Stop-G5Check {
    param([string]$Code, [string]$Message)
    $errorObject = New-Object System.InvalidOperationException($Message)
    $errorObject.Data['G5Code'] = $Code
    throw $errorObject
}

function ConvertTo-G5NativeArgument {
    param([AllowEmptyString()][string]$Value)
    '"' + ([regex]::Replace($Value, '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"'
}

function Stop-G5ChildProcess {
    param([System.Diagnostics.Process]$Process)
    if ($Process.HasExited) { return }
    # Stop only the tree rooted at the child PID we created, never by process name.
    $stopInfo = New-Object System.Diagnostics.ProcessStartInfo
    $stopInfo.FileName = Join-Path ([Environment]::SystemDirectory) 'taskkill.exe'
    $stopInfo.Arguments = '/PID {0} /T /F' -f $Process.Id
    $stopInfo.UseShellExecute = $false
    $stopInfo.CreateNoWindow = $true
    $stopInfo.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
    $stopInfo.RedirectStandardOutput = $true
    $stopInfo.RedirectStandardError = $true
    $stopper = New-Object System.Diagnostics.Process
    $stopper.StartInfo = $stopInfo
    try {
        [void]$stopper.Start()
        $null = $stopper.StandardOutput.ReadToEndAsync()
        $null = $stopper.StandardError.ReadToEndAsync()
        if (-not $stopper.WaitForExit(3000)) { $stopper.Kill() }
    }
    catch { } # A direct kill of our child is the fallback if taskkill is unavailable.
    finally { $stopper.Dispose() }
    if (-not $Process.HasExited) { $Process.Kill() }
    [void]$Process.WaitForExit(3000)
}

function Invoke-G5Process {
    param([string]$Executable, [string[]]$ArgumentList, [string]$Directory,
          [int]$TimeoutMilliseconds = 30000)
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $Executable
    $info.WorkingDirectory = $Directory
    $info.Arguments = (@($ArgumentList | ForEach-Object { ConvertTo-G5NativeArgument $_ }) -join ' ')
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.StandardOutputEncoding = New-Object System.Text.UTF8Encoding($false)
    $info.StandardErrorEncoding = New-Object System.Text.UTF8Encoding($false)
    # These settings affect only the child Git process, not Windows configuration.
    $info.EnvironmentVariables['GIT_TERMINAL_PROMPT'] = '0'
    $info.EnvironmentVariables['GCM_INTERACTIVE'] = 'Never'
    $info.EnvironmentVariables['GCM_GUI_PROMPT'] = 'false'
    $info.EnvironmentVariables['GIT_OPTIONAL_LOCKS'] = '0'
    $info.EnvironmentVariables['GIT_NO_REPLACE_OBJECTS'] = '1'
    $info.EnvironmentVariables['GIT_NO_LAZY_FETCH'] = '1'
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $info
    $started = $false
    try {
        [void]$process.Start()
        $started = $true
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        $timedOut = -not $process.WaitForExit($TimeoutMilliseconds)
        if ($timedOut) {
            Stop-G5ChildProcess $process
            return [pscustomobject]@{ ExitCode = -1; Out = ''; Err = ''; TimedOut = $true }
        }
        $process.WaitForExit()
        [pscustomobject]@{
            ExitCode = $process.ExitCode; Out = $stdout.Result
            Err = $stderr.Result; TimedOut = $false
        }
    }
    finally {
        if ($started -and -not $process.HasExited) { Stop-G5ChildProcess $process }
        $process.Dispose()
    }
}

function Get-G5GitPath {
    $command = Get-Command git -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $command) { Stop-G5Check 'GitUnavailable' 'Không tìm thấy Git trong PATH.' }
    $command.Source
}

function Invoke-G5Git {
    param([string]$GitPath, [string]$Root, [string[]]$GitArguments, [int]$TimeoutSeconds)
    $options = @(
        '--no-replace-objects', '-c', 'core.fsmonitor=false',
        '-c', 'core.hooksPath=/dev/null', '-c', 'core.quotePath=true',
        '-c', 'credential.interactive=false', '-c', 'http.sslVerify=true',
        '-c', 'http.followRedirects=false', '-c', 'http.lowSpeedLimit=1',
        '-c', 'http.lowSpeedTime=15', '-c', 'gc.auto=0',
        '-c', 'maintenance.auto=false', '-c', 'protocol.allow=never',
        '-c', 'protocol.https.allow=always'
    )
    Invoke-G5Process -Executable $GitPath -ArgumentList ($options + $GitArguments) `
        -Directory $Root -TimeoutMilliseconds ($TimeoutSeconds * 1000)
}

function Read-G5Git {
    param([string]$GitPath, [string]$Root, [string[]]$GitArguments, [int]$TimeoutSeconds)
    $result = Invoke-G5Git $GitPath $Root $GitArguments $TimeoutSeconds
    if ($result.TimedOut) { Stop-G5Check 'GitTimeout' 'Git quá thời gian chờ; dừng kiểm tra, không dùng dữ liệu remote cũ.' }
    if ($result.ExitCode -ne 0) { Stop-G5Check 'GitReadFailed' 'Không đọc được trạng thái Git. Hãy kiểm tra repository và thử lại.' }
    $result.Out
}

function Get-G5MetadataIssue {
    param($Item)
    if (([int64]$Item.Attributes -band (0x1000 -bor 0x40000 -bor 0x400000)) -ne 0) {
        return 'CloudNotLocal'
    }
    $linkProperty = $Item.PSObject.Properties['LinkType']
    if ($linkProperty -and $linkProperty.Value) { return 'LinkedPath' }
    return ''
}

function Get-G5RepositorySnapshot {
    param([string]$Root)
    $gitRoot = Join-Path $Root '.git'
    $gitPrefix = $gitRoot + [IO.Path]::DirectorySeparatorChar
    $critical = @((Join-Path $gitRoot 'HEAD'), (Join-Path $gitRoot 'index'), (Join-Path $gitRoot 'config'))
    $entries = New-Object 'System.Collections.Generic.List[string]'
    $queue = New-Object 'System.Collections.Generic.Stack[object]'
    $queue.Push((Get-Item -Force -LiteralPath $Root -ErrorAction Stop))
    while ($queue.Count) {
        $item = $queue.Pop()
        $issue = Get-G5MetadataIssue $item
        if ($issue) { Stop-G5Check $issue 'Có file chưa sẵn có cục bộ hoặc đường dẫn liên kết. Hãy kiểm tra OneDrive trước khi thử lại.' }
        if ($item.PSIsContainer) {
            # Local status/backup data is ignored by Git and may change concurrently.
            if ($item.FullName -eq (Join-Path $Root '.update-state')) { continue }
            foreach ($child in @(Get-ChildItem -Force -LiteralPath $item.FullName -ErrorAction Stop)) { $queue.Push($child) }
        }
        else {
            $inGit = $item.FullName.StartsWith($gitPrefix, [StringComparison]::OrdinalIgnoreCase)
            if ($inGit -and $item.Name.EndsWith('.lock', [StringComparison]::OrdinalIgnoreCase)) {
                Stop-G5Check 'GitBusy' 'Có khóa Git. Hãy chờ Git/OneDrive hoàn tất; không tự xóa khóa.'
            }
            if (-not $inGit -or $critical -contains $item.FullName) {
                $entries.Add(('{0}|{1}|{2}|{3}' -f $item.FullName, $item.Length,
                    $item.LastWriteTimeUtc.Ticks, [int64]$item.Attributes))
            }
        }
    }
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes(((@($entries | Sort-Object) -join "`n")))
        [Convert]::ToBase64String($sha.ComputeHash($bytes))
    }
    finally { $sha.Dispose() }
}

function Assert-G5GitEnvironment {
    foreach ($key in @('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE',
        'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_CONFIG_PARAMETERS',
        'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_SYSTEM')) {
        if ([Environment]::GetEnvironmentVariable($key, 'Process')) {
            Stop-G5Check 'GitEnvironmentOverride' 'Có biến môi trường chuyển hướng Git; dừng để tránh đọc sai repository.'
        }
    }
    $countText = [Environment]::GetEnvironmentVariable('GIT_CONFIG_COUNT', 'Process')
    if ($countText) {
        $count = 0
        if (-not [int]::TryParse($countText, [ref]$count) -or $count -lt 0 -or $count -gt 100) {
            Stop-G5Check 'GitEnvironmentOverride' 'Cấu hình Git trong môi trường không hợp lệ.'
        }
        for ($i = 0; $i -lt $count; $i++) {
            if ([Environment]::GetEnvironmentVariable("GIT_CONFIG_KEY_$i", 'Process') -ne 'safe.directory') {
                Stop-G5Check 'GitEnvironmentOverride' 'Có cấu hình Git tạm thời chưa được phép.'
            }
        }
    }
}

function Assert-G5Origin {
    param([string]$GitPath, [string]$Root, [int]$TimeoutSeconds)
    $expected = 'https://github.com/ngoctangms-sketch/AI-SMART-TV.git'
    foreach ($arguments in @(@('config', '--get-all', 'remote.origin.url'), @('remote', 'get-url', '--all', 'origin'))) {
        $urls = (Read-G5Git $GitPath $Root $arguments $TimeoutSeconds).TrimEnd("`r", "`n")
        if ($urls -cne $expected) {
            Stop-G5Check 'WrongOrigin' 'Origin không đúng HTTPS repository AI-SMART-TV đã chỉ định. Không fetch.'
        }
    }
}

function Invoke-G5UpdateCheck {
    param([string]$RepositoryPath, [int]$TimeoutSeconds = 30)
    Set-StrictMode -Version 2.0
    $ErrorActionPreference = 'Stop'
    $result = [ordered]@{
        Version = 'G5.0'; State = 'Stopped'; ExitCode = 2; Message = ''
        LocalCommit = $null; RemoteCommit = $null; Ahead = 0; Behind = 0
        ChangedFiles = @(); FetchSucceeded = $false
    }
    try {
        $root = [IO.Path]::GetFullPath($RepositoryPath).TrimEnd('\', '/')
        if ([IO.Path]::GetFileName($root) -cne 'AI-SMART-TV-GitHub') {
            Stop-G5Check 'WrongRepository' 'Chỉ kiểm tra bản sao có tên thư mục AI-SMART-TV-GitHub.'
        }
        $gitDirectory = Join-Path $root '.git'
        if (-not (Test-Path -LiteralPath $gitDirectory -PathType Container)) {
            Stop-G5Check 'WrongRepository' 'Không có thư mục .git độc lập trong bản sao này.'
        }
        Assert-G5GitEnvironment
        $before = Get-G5RepositorySnapshot $root
        $gitPath = Get-G5GitPath
        $top = (Read-G5Git $gitPath $root @('rev-parse', '--show-toplevel') $TimeoutSeconds).Trim()
        $actualGit = (Read-G5Git $gitPath $root @('rev-parse', '--absolute-git-dir') $TimeoutSeconds).Trim()
        $commonGit = (Read-G5Git $gitPath $root @('rev-parse', '--git-common-dir') $TimeoutSeconds).Trim()
        if (-not [IO.Path]::IsPathRooted($commonGit)) { $commonGit = Join-Path $root $commonGit }
        if (-not [string]::Equals([IO.Path]::GetFullPath($top), $root, [StringComparison]::OrdinalIgnoreCase) -or
            -not [string]::Equals([IO.Path]::GetFullPath($actualGit), $gitDirectory, [StringComparison]::OrdinalIgnoreCase) -or
            -not [string]::Equals([IO.Path]::GetFullPath($commonGit), $gitDirectory, [StringComparison]::OrdinalIgnoreCase)) {
            Stop-G5Check 'WrongRepository' 'Git không trỏ tới đúng bản sao độc lập.'
        }
        $shallow = (Read-G5Git $gitPath $root @('rev-parse', '--is-shallow-repository') $TimeoutSeconds).Trim()
        if ($shallow -ne 'false') { Stop-G5Check 'ShallowRepository' 'Không so sánh lịch sử của shallow repository.' }
        Assert-G5Origin $gitPath $root $TimeoutSeconds
        $branch = (Read-G5Git $gitPath $root @('symbolic-ref', '--quiet', '--short', 'HEAD') $TimeoutSeconds).Trim()
        if ($branch -cne 'main') { Stop-G5Check 'WrongBranch' 'Cần ở nhánh main; script không tự chuyển nhánh.' }
        $status = Read-G5Git $gitPath $root @('status', '--porcelain=v1', '--untracked-files=all', '--ignore-submodules=none') $TimeoutSeconds
        if (-not [string]::IsNullOrWhiteSpace($status)) { Stop-G5Check 'DirtyWorkingTree' 'Có thay đổi cục bộ hoặc file chưa theo dõi; không fetch.' }
        $local = (Read-G5Git $gitPath $root @('rev-parse', '--verify', 'HEAD^{commit}') $TimeoutSeconds).Trim()
        if ($local -notmatch '^[0-9a-f]{40}$') { Stop-G5Check 'InvalidCommit' 'Không xác minh được commit cục bộ.' }
        $result.LocalCommit = $local
        if ((Get-G5RepositorySnapshot $root) -cne $before) {
            Stop-G5Check 'FilesChanging' 'File đang thay đổi, có thể do OneDrive. Dừng trước fetch.'
        }
        $fetch = Invoke-G5Git $gitPath $root @('fetch', '--atomic', '--no-tags', '--no-recurse-submodules',
            '--no-prune', '--no-prune-tags', '--refmap=', '--no-write-commit-graph',
            '--no-write-fetch-head', '--no-auto-maintenance', 'origin',
            'refs/heads/main:refs/remotes/origin/main') $TimeoutSeconds
        if ($fetch.TimedOut) { Stop-G5Check 'FetchTimeout' 'Fetch quá thời gian chờ. Không dùng origin/main cũ để kết luận.' }
        if ($fetch.ExitCode -ne 0) {
            Stop-G5Check 'FetchFailed' 'Fetch thất bại: kiểm tra Internet, quyền GitHub, đăng nhập hoặc nhánh main. Không dùng dữ liệu cũ; không ép cập nhật ref.'
        }
        $result.FetchSucceeded = $true
        $remote = (Read-G5Git $gitPath $root @('rev-parse', '--verify', 'refs/remotes/origin/main^{commit}') $TimeoutSeconds).Trim()
        if ($remote -notmatch '^[0-9a-f]{40}$') { Stop-G5Check 'InvalidCommit' 'Không xác minh được origin/main sau fetch.' }
        $result.RemoteCommit = $remote
        $counts = (Read-G5Git $gitPath $root @('rev-list', '--left-right', '--count', "$local...$remote") $TimeoutSeconds).Trim()
        if ($counts -notmatch '^(\d+)\s+(\d+)$') { Stop-G5Check 'InvalidComparison' 'Kết quả so sánh Git không hợp lệ.' }
        $result.Ahead = [int]$Matches[1]; $result.Behind = [int]$Matches[2]
        if (($local -eq $remote) -ne ($result.Ahead -eq 0 -and $result.Behind -eq 0)) {
            Stop-G5Check 'InvalidComparison' 'Commit và số lượng khác biệt không nhất quán.'
        }
        if ($local -ne $remote) {
            $diff = Read-G5Git $gitPath $root @('diff', '--no-ext-diff', '--no-textconv', '--no-renames', '--name-status', $local, $remote, '--') $TimeoutSeconds
            $result.ChangedFiles = @($diff -split '\r?\n' | Where-Object { $_ })
        }
        Assert-G5Origin $gitPath $root $TimeoutSeconds
        $branchAfter = (Read-G5Git $gitPath $root @('symbolic-ref', '--quiet', '--short', 'HEAD') $TimeoutSeconds).Trim()
        $headAfter = (Read-G5Git $gitPath $root @('rev-parse', '--verify', 'HEAD^{commit}') $TimeoutSeconds).Trim()
        $remoteAfter = (Read-G5Git $gitPath $root @('rev-parse', '--verify', 'refs/remotes/origin/main^{commit}') $TimeoutSeconds).Trim()
        $statusAfter = Read-G5Git $gitPath $root @('status', '--porcelain=v1', '--untracked-files=all', '--ignore-submodules=none') $TimeoutSeconds
        if ($branchAfter -cne 'main' -or $headAfter -cne $local -or $remoteAfter -cne $remote -or
            -not [string]::IsNullOrWhiteSpace($statusAfter) -or (Get-G5RepositorySnapshot $root) -cne $before) {
            Stop-G5Check 'FilesChanging' 'Repository thay đổi trong lúc kiểm tra; không sử dụng kết quả để cập nhật.'
        }
        if ($result.Ahead -eq 0 -and $result.Behind -eq 0) {
            $result.State = 'UpToDate'; $result.ExitCode = 0; $result.Message = 'Không có commit mới trên origin/main tại thời điểm fetch.'
        }
        elseif ($result.Ahead -eq 0) {
            $result.State = 'UpdateAvailable'; $result.ExitCode = 0; $result.Message = 'Có phiên bản mới. Chỉ hiển thị để xem xét; chưa cài đặt.'
        }
        elseif ($result.Behind -eq 0) {
            $result.State = 'LocalAhead'; $result.ExitCode = 3; $result.Message = 'Bản cục bộ có commit riêng; dừng để xem xét thủ công.'
        }
        else {
            $result.State = 'Diverged'; $result.ExitCode = 4; $result.Message = 'Hai nhánh đã phân kỳ; dừng, không tự hợp nhất hoặc ghi đè.'
        }
    }
    catch {
        $result.State = 'Stopped'
        if ($_.Exception.Data.Contains('G5Code')) {
            $result.State = [string]$_.Exception.Data['G5Code']
            $result.Message = $_.Exception.Message
        }
        else { $result.Message = 'Không đọc được trạng thái an toàn. Kiểm tra quyền file, OneDrive và Git rồi thử lại.' }
        # Raw Git stderr/exception text could contain credentials or private paths.
        $result.ChangedFiles = @()
    }
    [pscustomobject]$result
}

if ($MyInvocation.InvocationName -ne '.') {
    # UTF-8 output for redirected JSON as well as Vietnamese messages; process only.
    try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }
    if ([string]::IsNullOrWhiteSpace($RepositoryPath)) {
        # Resolve at execution time: Windows PowerShell may bind param defaults
        # before $PSScriptRoot is initialized for a -File invocation.
        $RepositoryPath = [IO.Path]::GetDirectoryName($MyInvocation.MyCommand.Path)
    }
    $report = Invoke-G5UpdateCheck -RepositoryPath $RepositoryPath -TimeoutSeconds $TimeoutSeconds
    if ($AsJson) { $report | ConvertTo-Json -Depth 4 }
    else {
        Write-Output ("G5.0 - {0}: {1}" -f $report.State, $report.Message)
        if ($report.LocalCommit) { Write-Output ("Local main:  {0}" -f $report.LocalCommit) }
        if ($report.RemoteCommit) { Write-Output ("origin/main: {0}" -f $report.RemoteCommit) }
        Write-Output ("Commit cục bộ riêng: {0}; commit remote mới: {1}" -f $report.Ahead, $report.Behind)
        foreach ($changedFile in $report.ChangedFiles) { Write-Output $changedFile }
        Write-Output 'Không cài đặt bản cập nhật hoặc khởi động lại trợ lý.'
    }
    exit $report.ExitCode
}
