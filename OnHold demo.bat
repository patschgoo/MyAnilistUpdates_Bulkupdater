@echo off
cd /d "%~dp0"
where py >nul 2>nul && (py onhold_app.py --demo %*) || (python onhold_app.py --demo %*)
pause
