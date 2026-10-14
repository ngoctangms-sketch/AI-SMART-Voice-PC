#requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$ApplicationPath,
    [ValidatePattern('^[0-9a-f]{40}$')][string]$ApprovedCommit,
    [string]$RestoreTransaction,
    [string]$PythonPath
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false) } catch { }
$root = [IO.Path]::GetDirectoryName($MyInvocation.MyCommand.Path)
. (Join-Path $root 'update_support.ps1')
$lock = $null
try {
    $lock = Enter-G5Operation $root
    $python = Get-G5PythonPath $PythonPath
    if ($RestoreTransaction) {
        if ($ApprovedCommit) { throw 'Chỉ chọn triển khai hoặc khôi phục.' }
        $planPath = Join-Path $RestoreTransaction 'plan.json'
        $plan = Get-Content -Raw -Encoding UTF8 -LiteralPath $planPath | ConvertFrom-Json
        if (-not [string]::Equals([IO.Path]::GetFullPath($ApplicationPath), [IO.Path]::GetFullPath($plan.target), [StringComparison]::OrdinalIgnoreCase)) { throw 'RestoreTargetMismatch' }
        Write-Output 'Chỉ khôi phục mã nguồn từ backup, giữ nguyên cấu hình và dữ liệu. Không dừng trợ lý.'
        if ((Read-Host 'Nhập RESTORE để xác nhận cuối cùng') -cne 'RESTORE') { Write-Output 'Đã hủy.'; exit 3 }
        Invoke-G5Engine $root $python @('restore', '--repository', $root, '--transaction', $RestoreTransaction)
    }
    else {
        if (-not $ApprovedCommit) { throw 'Cần mã commit đầy đủ đã được bạn review; không dùng tên nhánh thay mã commit.' }
        $check = Invoke-G5UpdateCheck $root 30
        if ($check.ExitCode -ne 0 -or $check.RemoteCommit -cne $ApprovedCommit) { throw ('Không triển khai: ' + $check.State + '; commit phải là tip main vừa fetch.') }
        Write-Output ('Kho Git hiện tại: ' + $check.LocalCommit)
        Write-Output ('Phiên bản được chọn: ' + $ApprovedCommit)
        $prepared = Invoke-G5Engine $root $python @('prepare', '--repository', $root,
            '--application', $ApplicationPath, '--commit', $ApprovedCommit)
        Write-Output ('Backup bất biến: ' + $prepared.transaction)
        if ($prepared.first_baseline) { Write-Output 'Lần đầu: chưa xác định được phiên bản đang chạy; backup ghi lại mã nguồn hiện có để khôi phục.' }
        foreach ($name in $prepared.changed_files) { Write-Output ('Thay đổi mã nguồn: ' + $name) }
        Test-G5CandidateSyntax (Join-Path $prepared.transaction 'candidate')
        Test-G5TrustedSuite $root $python
        Write-Output 'Kiểm tra tĩnh ứng viên và kiểm thử tin cậy đã đạt. Không chạy mã ứng viên, microphone hoặc setup Windows.'
        Write-Output 'Chỉ 9 file mã nguồn được áp dụng. Cấu hình, lịch sử, file nhớ và backup không bị ghi đè.'
        Write-Output 'Không đóng hoặc khởi động lại trợ lý. Sau khi áp dụng, cần tự quyết định thời điểm khởi động lại và thử microphone.'
        $phrase = 'APPLY ' + $ApprovedCommit
        if ((Read-Host ('Nhập ' + $phrase + ' để xác nhận cuối cùng')) -cne $phrase) { Write-Output 'Đã hủy; giữ backup để xem xét.'; exit 3 }
        Invoke-G5Engine $root $python @('apply', '--repository', $root, '--transaction', $prepared.transaction)
    }
    Write-Output 'Hoàn tất thao tác file, chưa xác nhận hoạt động microphone thật. Không tự khởi động lại.'
}
catch {
    Write-Output ('Đã dừng: ' + $_.Exception.Message)
    Write-Output 'Giữ backup; không xóa dữ liệu hoặc ép triển khai. Xem G5_SAFE_GITHUB_UPDATE.md.'
    exit 2
}
finally { if ($lock) { $lock.Dispose() } }
