# -*- coding: utf-8 -*-
"""Генерация XML и регистрация задачи Планировщика OtradnoeNewsInbox.

Запуск раз в 2 минуты, невидимо через run_inbox.vbs (он зовёт
run_inbox.bat, тот — inbox.py). Регистрация — schtasks /Create /XML,
по той же схеме, что register_post_task.py.
"""
import datetime
import os
import subprocess

DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # корень проекта
USER = os.environ.get("USERNAME", "user")
COMP = os.environ.get("COMPUTERNAME", "localhost")
START = (datetime.datetime.now() + datetime.timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%S+03:00")

XML = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>
    <TimeTrigger>
      <Repetition>
        <Interval>PT2M</Interval>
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
    <ExecutionTimeLimit>PT5M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>"{DIR}\\launcher\\run_inbox.vbs"</Arguments>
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

xml_path = os.path.join(DIR, "_probe", "inbox_task.xml")
with open(xml_path, "w", encoding="utf-16") as f:
    f.write(XML)
print("XML записан:", xml_path)
print("Arguments в XML:", f'"{DIR}\\launcher\\run_inbox.vbs"')
print("Старт:", START)

# Регистрация (schtasks через subprocess — без искажения путей bash'ем)
r = subprocess.run(
    ["schtasks", "/Create", "/TN", "OtradnoeNewsInbox", "/XML", xml_path, "/F"],
    capture_output=True,
)
out = r.stdout.decode("cp866", errors="replace").strip()
err = r.stderr.decode("cp866", errors="replace").strip()
print("schtasks:", out or err)
print("код возврата:", r.returncode)
