# -*- coding: utf-8 -*-
"""Генерация XML и регистрация задачи еженедельного промо-поста:
OtradnoeNewsReferral (каждый понедельник 21:00).

Невидимый запуск через run_referral.vbs. Правила публикации (окно,
догон, минимум 3 дня между постами) проверяет сам referral_post.py
по _state/referral_posted.json; задача только запускает скрипт:
- еженедельный триггер «понедельник 21:00»;
- триггер «при входе в систему» — догон пропущенного понедельника
  при первом включении (плюс StartWhenAvailable);
- повторов нет: сколько раз задача ни запустилась бы за неделю,
  пост выйдет не чаще одного раза в недельное окно (решает скрипт).
Регистрация: schtasks /Create /XML (XML-механизм, как у остальных
задач проекта; PowerShell-вариант не используется — см. CLAUDE.md).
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
      <StartBoundary>{tomorrow}T21:00:00+03:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByWeek>
        <WeeksInterval>1</WeeksInterval>
        <DaysOfWeek>
          <Monday />
        </DaysOfWeek>
      </ScheduleByWeek>
    </CalendarTrigger>
    <LogonTrigger>
      <Enabled>true</Enabled>
    </LogonTrigger>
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
      <Arguments>"{DIR}\\launcher\\run_referral.vbs"</Arguments>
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

NAME = "OtradnoeNewsReferral"

xml = XML_TEMPLATE.format(DIR=DIR, USER=USER, COMP=COMP, tomorrow=TOMORROW)
xml_path = os.path.join(DIR, "_probe", NAME + ".xml")
with open(xml_path, "w", encoding="utf-16") as f:
    f.write(xml)
print(f"{NAME}: XML записан (еженедельно Пн 21:00 + при входе, run_referral.vbs)")

r = subprocess.run(
    ["schtasks", "/Create", "/TN", NAME, "/XML", xml_path, "/F"],
    capture_output=True,
)
out = r.stdout.decode("cp866", errors="replace").strip()
err = r.stderr.decode("cp866", errors="replace").strip()
print(f"  schtasks: {out or err} (код {r.returncode})")
