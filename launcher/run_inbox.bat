@echo off
rem Приём сообщений читателей (задача OtradnoeNewsInbox, каждые 2 минуты):
rem inbox.py забирает личные сообщения боту и пересылает администратору.
rem stdout в ОТДЕЛЬНЫЙ файл: inbox.py сам пишет logs\inbox.log
rem %~dp0 — папка launcher\; поднимаемся в корень проекта
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
if not exist logs mkdir logs
".venv\Scripts\python.exe" scripts\inbox.py >> logs\inbox_stdout.log 2>&1
