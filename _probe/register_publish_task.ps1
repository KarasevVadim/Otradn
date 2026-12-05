# Регистрация задачи публикации OtradnoeNewsPublish (каждые 2 минуты).
# Кириллических литералов в файле нет: путь проекта выводится из
# расположения скрипта (родитель _probe), чтобы не зависеть от кодировки.
$probeDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$dir = Split-Path -Parent $probeDir
$vbsPath = Join-Path $dir "run_post.vbs"
if (-not (Test-Path $vbsPath)) { throw "VBS not found: $vbsPath" }
$vbsArgs = '"' + $vbsPath + '"'
$action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument $vbsArgs -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 2) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName "OtradnoeNewsPublish" -Action $action -Trigger $trigger `
    -Settings $settings -Force | Out-Null
$t = Get-ScheduledTask -TaskName "OtradnoeNewsPublish"
$t | Select-Object TaskName, State | Format-Table -AutoSize
$t.Triggers | Select-Object StartBoundary, RepetitionInterval, RepetitionDuration | Format-List
$t.Actions | Select-Object Execute, Argument, WorkingDirectory | Format-List
