@echo off
cd /d "C:\Users\raoka\Documents\Ideas\Agents\Wharton Digest"
if not exist logs mkdir logs

:loop
venv\Scripts\python listener.py
echo [%date% %time%] Listener exited — restarting in 5 seconds...
timeout /t 5 /nobreak >nul
goto loop
