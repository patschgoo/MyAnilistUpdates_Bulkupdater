@echo off
cd /d "%~dp0"
where py >nul 2>nul && (py onhold_app.py %*) || (python onhold_app.py %*)
pause
