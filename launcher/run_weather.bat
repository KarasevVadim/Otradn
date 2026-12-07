@echo off
rem Погодные посты (задачи OtradnoeNewsWeatherMorning / Evening):
rem stdout в ОТДЕЛЬНЫЙ файл: weather_post.py сам пишет logs\weather.log,
rem а повторное открытие файла из-под cmd-редиректа даёт PermissionError
rem %~dp0 — папка launcher\; поднимаемся в корень проекта
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
if not exist logs mkdir logs
".venv\Scripts\python.exe" scripts\weather_post.py %1 %2 >> logs\weather_stdout.log 2>&1
