# -*- coding: utf-8 -*-
"""Генерация XML и регистрация погодных задач Планировщика:
OtradnoeNewsWeatherMorning (ежедневно 06:00, пост погоды на сегодня)
и OtradnoeNewsWeatherEvening (ежедневно 18:00, прогноз на завтра).

Невидимый запуск через run_weather.vbs / run_weather_evening.vbs.
Повтор попытки каждый час (Repetition): если прокси лежал или компьютер
был выключен — пост уйдёт позже, но в пределах окна самого скрипта
(утро 06:00–10:00, вечер до 23:30; окно проверяет weather_post.py).
Регистрация: schtasks /Create /XML.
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
        <Duration>{duration}</Duration>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>{tomorrow}T{start}:00+03:00</StartBoundary>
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
    <ExecutionTimeLimit>PT5M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>"{DIR}\\{vbs}"</Arguments>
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

# имя задачи → (vbs, время старта, длительность повторов)
TASKS = {
    "OtradnoeNewsWeatherMorning": ("launcher\\run_weather.vbs", "06:00", "PT4H"),   # 06, 07, 08, 09
    "OtradnoeNewsWeatherEvening": ("launcher\\run_weather_evening.vbs", "18:00", "PT5H"),  # 18…23
}

for name, (vbs, start, duration) in TASKS.items():
    xml = XML_TEMPLATE.format(DIR=DIR, USER=USER, COMP=COMP,
                              tomorrow=TOMORROW, start=start,
                              duration=duration, vbs=vbs)
    xml_path = os.path.join(DIR, "_probe", name + ".xml")
    with open(xml_path, "w", encoding="utf-16") as f:
        f.write(xml)
    print(f"{name}: XML записан ({vbs}, ежедневно {start}, повторы каждый час {duration})")

    r = subprocess.run(
        ["schtasks", "/Create", "/TN", name, "/XML", xml_path, "/F"],
        capture_output=True,
    )
    out = r.stdout.decode("cp866", errors="replace").strip()
    err = r.stderr.decode("cp866", errors="replace").strip()
    print(f"  schtasks: {out or err} (код {r.returncode})")
