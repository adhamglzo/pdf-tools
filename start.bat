@echo off
rem Start PDF Tools: double-click this file (or the Desktop shortcut). Close this window to stop.
title PDF Tools
cd /d "%~dp0"
if not defined PORT set PORT=8000
set URL=http://localhost:%PORT%

rem Already running? Just open the page.
netstat -ano | findstr /r /c:":%PORT% .*LISTENING" >nul
if not errorlevel 1 (
  if not defined NOBROWSER start "" "%URL%"
  exit /b 0
)

if not exist ".venv\Scripts\python.exe" (
  echo Setup is missing: the .venv folder was not found.
  pause
  exit /b 1
)

echo PDF Tools is running at %URL%
echo Keep this window open (you can minimize it). Close it to stop.
echo.
rem Open the browser once the server answers.
if not defined NOBROWSER start "" /b powershell -NoProfile -Command "for($i=0;$i -lt 40;$i++){try{$c=New-Object Net.Sockets.TcpClient('127.0.0.1',%PORT%);$c.Close();break}catch{Start-Sleep -Milliseconds 250}}; Start-Process '%URL%'"
".venv\Scripts\python.exe" -m uvicorn main:app --port %PORT%
if errorlevel 1 pause
