@echo off
rem Un solo mando: .\bot iniciar ^| parar ^| grabar ^| estado ^| salir   (sin nada muestra la ayuda)
py -X utf8 -W ignore "%~dp0scripts\mando.py" %*
