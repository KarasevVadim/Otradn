# -*- coding: utf-8 -*-
"""Регистрация задачи OtradnoeNewsCollect через XML: каждый час, бесконечно.

PowerShell-вариант (register_task.ps1) теряет интервал повтора при
кириллических путях, поэтому надёжнее schtasks /Create /XML.
"""
import datetime
import os
import subprocess

DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USER = os.environ.get("USERNAME", "user")
COMP = os.environ.get("COMPUTERNAME", "localhost")
START = "2026-11-15T22:00:00+03:00"

# Запуск через невидимую обёртку: wscript.exe -> run_collect.vbs -> run_collect.bat.
# Прямой запуск bat из задачи показывал консольное окно каждый час.


XML = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>
    <TimeTrigger>
      <Repetition>
        <Interval>PT1H</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>{START}</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT30M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>"{DIR}\\launcher\\run_collect.vbs"</Arguments>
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

xml_path = os.path.join(DIR, "_probe", "collect_task.xml")
with open(xml_path, "w", encoding="utf-16") as f:
    f.write(XML)
print("XML записан, старт повтора:", START)

r = subprocess.run(
    ["schtasks", "/Create", "/TN", "OtradnoeNewsCollect", "/XML", xml_path, "/F"],
    capture_output=True,
)
print("schtasks:", r.stdout.decode("cp866", errors="replace").strip()
      or r.stderr.decode("cp866", errors="replace").strip())
print("код возврата:", r.returncode)
