# Одноразовая проверка статуса задач OtradnoeNews (только чтение, ASCII-вывод)
$ts = Get-ScheduledTask | Where-Object { $_.TaskName -like 'Otradnoe*' }
foreach ($t in $ts) {
    $i = $t | Get-ScheduledTaskInfo
    Write-Output ($t.TaskName + ' | state=' + $t.State + ' | last=' + $i.LastRunTime + ' | code=' + $i.LastTaskResult + ' | next=' + $i.NextRunTime)
}
