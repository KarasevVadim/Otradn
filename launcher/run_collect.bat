@echo off
rem Ежечасный сбор новостей, запуск из Планировщика Windows (задача OtradnoeNewsCollect)
rem %~dp0 — папка launcher\; поднимаемся в корень проекта, откуда берутся
rem .venv\, scripts\, config\, logs\ и digest_raw\
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
if not exist logs mkdir logs
echo ===== %date% %time% ===== >> logs\collect.log
".venv\Scripts\python.exe" scripts\collect.py --hours 24 >> logs\collect.log 2>&1
".venv\Scripts\python.exe" scripts\select.py >> logs\select.log 2>&1
".venv\Scripts\python.exe" scripts\cleanup.py >> logs\cleanup_stdout.log 2>&1
rem Контроль качества картинок после сборки страниц: если страниц нет — просто пропустит
if exist digest_selected.json if not "%SKIP_IMAGES%"=="1" (
    ".venv\Scripts\python.exe" scripts\make_html.py >> logs\make_html.log 2>&1
    ".venv\Scripts\python.exe" scripts\verify_images.py >> logs\verify.log 2>&1
)
rem Публикация сразу после отбора: все неопубликованные новости из дайджеста
rem (stdout в отдельный файл: publish.log пишет сам post.py изнутри)
if exist digest_selected.json ".venv\Scripts\python.exe" scripts\post.py >> logs\publish_stdout.log 2>&1
