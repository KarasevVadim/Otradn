# Отрадное — автоматический Telegram-канал местных новостей

Автоматизированный конвейер для Telegram-канала «Отрадное» (местные новости
района Отрадное, Москва): каждый час собирает новости с местных источников,
отбирает главное, собирает HTML-дайджест с картинками и публикует посты в канал
по мере поступления. Плюс погодные посты утром и вечером, приём сообщений
читателей через бота и еженедельный промо-пост.

Всё работает без участия человека: задачи Планировщика Windows запускают
скрипты невидимо (через VBS-обёртки), повторная публикация исключается
отметками в `_state/`, а доступ в Telegram идёт через прокси Psiphon.

## Скриншоты

Пример сгенерированной страницы статьи дайджеста:

![Статья дайджеста](docs/images/screenshot-article.png)

![Статья дайджеста — пример 2](docs/images/screenshot-article-2.png)

## Возможности

- **Сбор новостей** (`scripts/collect.py`) — RSS и HTML-источники из `config/sources.json`,
  сырьё складывается в `digest_raw/ГГГГ-ММ-ДД.json`.
- **Отбор** (`scripts/select.py`) — фильтры содержания, пороги значимости, дедупликация
  по похожести текста (`scripts/textsim.py`), стоп-лист мата (`config/profanity.txt`).
  Правила отбора описаны в `docs/ПРАВИЛА_публикации.md`.
- **Сборка дайджеста** (`scripts/build_digest.py`, `scripts/make_html.py`) — HTML-дайджест дня
  в `digest/ГГГГ-ММ-ДД/` со стилем из `config/style.json` и подбором картинок цепочкой.
- **Контроль картинок** (`scripts/verify_images.py`) — зрительная проверка соответствия
  картинок текстам, забракованные заменяются заново.
- **Публикация** (`scripts/post.py`) — отправка постов в Telegram через прокси
  (SOCKS5 Psiphon), очередь, защита от повторов, соблюдение лимитов API.
- **Сообщения читателей** (`scripts/inbox.py`) — под каждым постом кнопка «Прислать
  новость»; сообщения бота пересылаются владельцу, автору уходит авто-ответ.
- **Погодные посты** (`scripts/weather_post.py`) — утром погода сейчас и на сегодня,
  вечером прогноз на завтра (API Open-Meteo, без ключа); публикация в окнах
  07:00–10:00 и 18:00–23:30.
- **Промо-пост** (`scripts/referral_post.py`) — еженедельно в понедельник в 21:00,
  не чаще одного поста в неделю и не чаще раза в 3 дня.
- **Чистка** (`scripts/cleanup.py`) — удаляет дайджесты и сырьё старше 7 дней
  (по дате в имени файла/папки).

## Схема конвейера

```
источники (config/sources.json)
        │  каждый час (OtradnoeNewsCollect → launcher/run_collect.bat)
        ▼
scripts/collect.py ──► digest_raw/ГГГГ-ММ-ДД.json
        ▼
scripts/select.py ──► digest_selected.json
        ▼
scripts/make_html.py + scripts/verify_images.py ──► digest/ГГГГ-ММ-ДД/  (HTML + картинки)
        ▼
scripts/post.py ──► Telegram-канал  (каждые 2 минуты, OtradnoeNewsPublish, через Psiphon)
```

## Запуск

Требования: Windows, Python 3.x, прокси Psiphon для доступа к Telegram API.

```powershell
# виртуальное окружение проекта
.venv\Scripts\python.exe scripts/collect.py --hours 24   # сбор
.venv\Scripts\python.exe scripts/select.py               # отбор
.venv\Scripts\python.exe scripts/make_html.py            # сборка HTML
.venv\Scripts\python.exe scripts/verify_images.py        # контроль картинок
.venv\Scripts\python.exe scripts/post.py                 # публикация (нужен Psiphon)
```

Полный часовой цикл (сбор → отбор → чистка → HTML → картинки → публикация)
выполняет `launcher/run_collect.bat` — его и запускает Планировщик.

## Задачи Планировщика Windows

| Задача | Расписание | Что делает |
|---|---|---|
| `OtradnoeNewsCollect` | каждый час | сбор → отбор → чистка → HTML → картинки |
| `OtradnoeNewsPublish` | каждые 2 минуты | публикация новых постов |
| `OtradnoeNewsInbox` | каждые 2 минуты | приём сообщений читателей |
| `OtradnoeNewsWeatherMorning` | 07:00 | утренний погодный пост |
| `OtradnoeNewsWeatherEvening` | 18:00 | вечерний прогноз |
| `OtradnoeNewsReferral` | Пн 21:00 | промо-пост |
| `PsiphonWatchdog` | фоново | следит за туннелем Psiphon |

Все задачи запускаются невидимо через VBS-обёртки. Пересоздание —
XML-механизмом скриптами `_probe/register_*.py`.

## Структура проекта

```
├── CLAUDE.md                      # правила работы с проектом
├── docs/                          # документы
│   ├── ПРАВИЛА_публикации.md      # отбор и оформление постов
│   └── ПЛАН_публикация_и_черное_окно.md
├── config/                        # настройки конвейера
│   ├── sources.json               # источники новостей
│   ├── style.json                 # стиль дайджеста
│   ├── profanity.txt              # стоп-лист мата
│   └── source_candidates.json     # кандидаты в источники
├── scripts/                       # скрипты конвейера (python)
│   ├── collect.py, select.py, build_digest.py, make_html.py
│   ├── verify_images.py, post.py, inbox.py
│   └── weather_post.py, referral_post.py, cleanup.py, textsim.py
├── launcher/                      # обёртки запуска для Планировщика (run_*.bat, run_*.vbs)
├── _probe/                        # регистрация задач (XML), история изменений
├── _state/                        # отметки «уже сделано» (повторы исключены)
├── digest_raw/                    # сырьё: ГГГГ-ММ-ДД.json
├── digest/                        # готовые дайджесты: digest/ГГГГ-ММ-ДД/
├── logs/                          # журналы всех скриптов
└── tmp/                           # черновики
```

## Безопасность

- `.env` хранит токен бота и `ADMIN_CHAT_ID` — в git не попадает
  (см. `.gitignore`), публиковать нельзя.
- Psiphon используется только в режиме прокси (SOCKS 127.0.0.1:8081);
  через него ходит только `scripts/post.py`, остальной трафик — напрямую.

## Скиллы Claude Code

В `.claude/skills/` лежат скиллы с методиками работы по ролям: `project-guide`
(общий путеводитель по репозиторию), `collector`, `selector`, `illustrator`,
`publisher`, `moderator`, `scout`, `technician`, `dispatcher`, `telegram-post`.
Коллегам достаточно скопировать папку `.claude/` — скиллы подхватятся локально.
