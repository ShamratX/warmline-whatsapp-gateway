@echo off
rem Windows: double-click to start. For 24/7, add this file to Task Scheduler
rem ("At log on", "Restart if the task fails: every 1 minute").
cd /d "%~dp0\.."
.venv\Scripts\python.exe wa.py start
pause
