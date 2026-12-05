$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$bat = Join-Path $dir 'run_collect.bat'
$action = New-ScheduledTaskAction -Execute $bat -WorkingDirectory $dir
# Ежечасный запуск: старт в 00:00, повтор каждый час, бесконечно
$t1 = New-ScheduledTaskTrigger -Once -At '2026-11-16 00:00' -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable
Register-ScheduledTask -TaskName 'OtradnoeNewsCollect' -Action $action -Trigger $t1 -Settings $settings -Force | Out-Null
Get-ScheduledTask -TaskName 'OtradnoeNewsCollect' | Select-Object TaskName, State
(Get-ScheduledTask -TaskName 'OtradnoeNewsCollect').Triggers | Select-Object StartBoundary, Repetition
