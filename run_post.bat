@echo off
rem Частая публикация (задача OtradnoeNewsPublish, каждые 2 минуты):
rem публикует неопубликованные новости из отобранного дайджеста.
rem stdout в ОТДЕЛЬНЫЙ файл: post.py сам пишет logs\publish.log, а
rem повторное открытие файла из-под cmd-редиректа даёт PermissionError
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if not exist logs mkdir logs
".venv\Scripts\python.exe" post.py >> logs\publish_stdout.log 2>&1
