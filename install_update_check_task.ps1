#requires -Version 5.1
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetDirectoryName($MyInvocation.MyCommand.Path)
. (Join-Path $root 'update_support.ps1')
$check = Invoke-G5UpdateCheck $root 30
if ($check.ExitCode -ne 0) { throw ('Chưa đăng ký tác vụ: ' + $check.State) }
$taskName = 'AISmartTV-G5-UpdateCheck'
$shell = Join-Path ([Environment]::SystemDirectory) 'WindowsPowerShell\v1.0\powershell.exe'
$runner = Join-Path $root 'run_scheduled_update_check.ps1'
$arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $runner + '"'
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing) {
    if (@($existing.Actions).Count -ne 1 -or $existing.Actions[0].Execute -ine $shell -or
        $existing.Actions[0].Arguments -cne $arguments -or $existing.Actions[0].WorkingDirectory -ine $root -or
        $existing.Principal.UserId -ne $sid -or $existing.Principal.LogonType -ne 'Interactive' -or
        $existing.Principal.RunLevel -ne 'Limited' -or @($existing.Triggers).Count -ne 1 -or
        $existing.Triggers[0].Repetition.Interval -ne 'PT6H' -or
        $existing.Triggers[0].Repetition.Duration -or -not $existing.Settings.Enabled) {
        throw 'Đã có tác vụ cùng tên khác cấu hình; không ghi đè.'
    }
    Write-Output 'Tác vụ đúng cấu hình đã tồn tại; không ghi đè.'
}
else {
    $action = New-ScheduledTaskAction -Execute $shell -Argument $arguments -WorkingDirectory $root
    $trigger = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(5)) -RepetitionInterval (New-TimeSpan -Hours 6)
    $principal = New-ScheduledTaskPrincipal -UserId $sid -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Description 'G5.0: fetch/check only every 6 hours; never install or restart AI Smart TV.' | Out-Null
    Write-Output 'Đã tạo tác vụ kiểm tra mỗi 6 giờ, quyền người dùng thường, chỉ khi đăng nhập.'
}
