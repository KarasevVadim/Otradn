---
name: technician
description: Методика техника инфраструктуры «Отрадное». Применять при проверке статуса задач Планировщика, диагностике прокси Psiphon, пересоздании задач, чистке устаревших файлов и любой общей неисправности конвейера (сбор/публикация не идут).
---

# Методика: техника инфраструктуры

## Задачи Планировщика Windows

- Карта задач:
  - `OtradnoeNewsCollect` — каждый час, невидимо через `run_collect.vbs` → `run_collect.bat`.
  - `OtradnoeNewsPublish` и `OtradnoeNewsInbox` — каждые 2 минуты.
  - `OtradnoeNewsWeatherMorning` (07:00) и `OtradnoeNewsWeatherEvening` (18:00) — с почасовыми повторами.
  - `PsiphonWatchdog` — сторож туннеля Psiphon.
  - `OtradnoeNewsWake` — будит ПК в 05:50.
- Задачи не стартуют от батареи (`DisallowStartIfOnBatteries`).
- Пересоздание задач — только XML-механизмом: `_probe/register_collect_task.py`,
  `register_post_task.py`, `register_inbox_task.py`, `register_weather_task.py`.
- PowerShell-вариант `register_task.ps1` теряет интервал повтора — не использовать.

## Невидимый запуск

- VBS-обёртки: `run_collect.vbs`, `run_weather.vbs`, `run_weather_evening.vbs`,
  `run_inbox.vbs` — чёрное окно cmd.exe не должно мигать.
- VBS хранят путь к проекту в Windows-1251 — при переносе проекта в другую
  папку их надо править.
- .bat — только CRLF: LF ломает cmd.exe; тестировать кликом из Explorer,
  не из Git Bash.

## Psiphon

- Только режим ПРОКСИ: SOCKS 127.0.0.1:8081. HTTP-порт 8080 несовместим с
  python — не использовать.
- Режим VPN опасен: перехватывает весь трафик, банки увидят чужой IP.
- Прокси нужен только для Telegram; сайты читаются напрямую.
- Проверка живости — TCP-подключение к порту 8081 (таймаут 2 сек).
- Запуск Psiphon — ярлыком «Запуск Psiphon»: он гасит системный прокси,
  через Psiphon ходит только `post.py`.

## Диагностика

- Только чтение, можно без разрешения:
  - `schtasks /query /tn <имя> /v`
  - `Get-ScheduledTask`
- Логи: `logs/collect.log`, `logs/select.log`, `logs/publish.log`,
  `logs/publish_traceback.log`, `logs/weather.log`, `logs/cleanup.log`.

## Чистка (cleanup.py)

- `KEEP_DAYS = 7`, отсечка «сегодня − 7 дней».
- Удаляет безвозвратно (мимо корзины): `digest_raw/ГГГГ-ММ-ДД.json` и папки
  `digest/ГГГГ-ММ-ДД` целиком; черновики `tmp/` старше 24 часов.
- Выполняется не чаще раза в сутки (метка `_state/last_cleanup.json`).

## Имена файлов и границы удаления

- Имена файлов с датой — только `ГГГГ-ММ-ДД`; названия итоговых артефактов
  не менять: по ним чистка и контроль качества находят свои данные.
- Из списка файлов «на удаление не трогать» ничего не удалять (конвейерные:
  `collect.py`, `select.py`, `build_digest.py`, `make_html.py`,
  `verify_images.py`, `cleanup.py`, `post.py`, `inbox.py`, `weather_post.py`,
  `run_collect.bat` и конфиги).
