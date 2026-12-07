' Скрытый запуск ежечасного сбора (задача OtradnoeNewsCollect).
' Окно cmd не появляется: второй аргумент 0 = скрытый режим.
' ВАЖНО: файл хранится в кодировке Windows-1251 (ANSI), иначе
' WScript исказит кириллический путь и запуск сорвётся.
Set shell = CreateObject("WScript.Shell")
shell.Run """C:\Projects\Телеграм_канал_отрадное\launcher\run_collect.bat""", 0, False
