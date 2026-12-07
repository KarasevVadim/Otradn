# -*- coding: utf-8 -*-
"""Регистрация задачи OtradnoeSourcesReminder через XML: каждый день в 10:00.

Окно с кандидатами в источники показывается только если source_candidates.json
непуст (проверяет _probe/sources_reminder.py). Аналогично register_collect_task.py:
schtasks /Create /XML, запуск через невидимую обёртку run_reminder.vbs.
"""
import os
import subprocess

DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USER = os.environ.get("USERNAME", "user")
COMP = os.environ.get("COMPUTERNAME", "localhost")
START = "2026-11-18T10:00:00+03:00"

XML = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>{START}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT1H</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>"{DIR}\\launcher\\run_reminder.vbs"</Arguments>
      <WorkingDirectory>{DIR}</WorkingDirectory>
    </Exec>
  </Actions>
  <Principals>
    <Principal id="Author">
      <UserId>{COMP}\\{USER}</UserId>
      <LogonType>InteractiveToken</LogonType>
    </Principal>
  </Principals>
</Task>
"""

xml_path = os.path.join(DIR, "_probe", "reminder_task.xml")
with open(xml_path, "w", encoding="utf-16") as f:
    f.write(XML)
print("XML записан:", xml_path)
print("Старт:", START)

result = subprocess.run(
    ["schtasks", "/Create", "/TN", "OtradnoeSourcesReminder", "/XML", xml_path, "/F"],
    capture_output=True, text=True,
)
print("schtasks:", result.returncode, result.stdout.strip(), result.stderr.strip())
