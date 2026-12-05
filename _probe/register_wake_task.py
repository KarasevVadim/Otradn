# -*- coding: utf-8 -*-
"""Регистрация задачи-будильника OtradnoeNewsWake в Планировщике.

Задача будит ноутбук из ждущего режима (WakeToRun) ежечасно с 05:50
до ~23:00, чтобы конвейер (погода в 06:00, сбор каждый час, публикация)
работал в дневное время, а ночью ноутбук спал по обычным правилам.
Само действие — пустой VBS (никаких окон, ничего не делает).
Регистрация: schtasks /Create /XML (тот же механизм, что у weather-задач).
"""
import datetime
import os
import subprocess

DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # корень проекта
USER = os.environ.get("USERNAME", "user")
COMP = os.environ.get("COMPUTERNAME", "localhost")

# ближайшее завтра для StartBoundary (время — местное = московское)
TOMORROW = (datetime.datetime.now() + datetime.timedelta(days=1)).strftime("%Y-%m-%d")

XML_TEMPLATE = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>
    <CalendarTrigger>
      <Repetition>
        <Interval>PT1H</Interval>
        <Duration>PT17H10M</Duration>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>{tomorrow}T05:50:00+03:00</StartBoundary>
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
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <WakeToRun>true</WakeToRun>
    <ExecutionTimeLimit>PT1M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>//B "{DIR}\\run_wake.vbs"</Arguments>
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

TASK_NAME = "OtradnoeNewsWake"

xml = XML_TEMPLATE.format(DIR=DIR, USER=USER, COMP=COMP, tomorrow=TOMORROW)
xml_path = os.path.join(DIR, "_probe", TASK_NAME + ".xml")
with open(xml_path, "w", encoding="utf-16") as f:
    f.write(xml)
print(f"{TASK_NAME}: XML записан (ежедневно 05:50, повторы каждый час PT17H10M, WakeToRun)")

r = subprocess.run(["schtasks", "/Create", "/TN", TASK_NAME, "/XML", xml_path, "/F"],
                   capture_output=True)
out = r.stdout.decode("cp866", errors="replace").strip()
err = r.stderr.decode("cp866", errors="replace").strip()
print(f"  schtasks: {out or err} (код {r.returncode})")
