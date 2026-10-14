#requires -Version 5.1
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetDirectoryName($MyInvocation.MyCommand.Path)
. (Join-Path $root 'update_support.ps1')
$lock = $null
$exitCode = 2
try {
    $lock = Enter-G5Operation $root
    $report = Invoke-G5UpdateCheck $root 30
    $report | Add-Member NoteProperty CheckedUtc ([DateTime]::UtcNow.ToString('o'))
    $report | Add-Member NoteProperty Instructions 'Xem G5_SAFE_GITHUB_UPDATE.md; chỉ áp dụng commit đã review bằng apply_approved_update.ps1.'
    $exitCode = $report.ExitCode
}
catch {
    $report = [pscustomobject]@{ State='ScheduledCheckStopped'; ExitCode=2;
        Message='Không kiểm tra được hoặc có thao tác khác đang chạy. Không cài đặt.';
        CheckedUtc=[DateTime]::UtcNow.ToString('o') }
}
finally { if ($lock) { $lock.Dispose() } }
$state = Join-Path $root '.update-state'
if (Test-Path -LiteralPath $state) {
    if (Get-G5MetadataIssue (Get-Item -Force -LiteralPath $state)) { exit 2 }
    $temporary = Join-Path $state ('status-' + [Guid]::NewGuid().ToString('N') + '.tmp')
    [IO.File]::WriteAllText($temporary, ($report | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $temporary -Destination (Join-Path $state 'status.json') -Force
}
exit $exitCode
