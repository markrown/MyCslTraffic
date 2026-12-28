@echo off
rem MyCslTraffic editor launcher (ASCII only, CRLF line endings)
setlocal
cd /d "%~dp0"

set "PY="
for /d %%D in ("%LOCALAPPDATA%\Python\pythoncore-*") do if exist "%%~fD\python.exe" set "PY=%%~fD\python.exe"
if not defined PY for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if exist "%%~fD\python.exe" set "PY=%%~fD\python.exe"
if not defined PY where python >nul 2>nul && set "PY=python"

if not defined PY goto NOPY
echo Starting editor with: %PY%
"%PY%" "%~dp0editor\editor.py"
if errorlevel 1 goto ERR
goto :eof

:NOPY
echo.
echo Python not found. Install a full Python 3 build (with tkinter), then run:
echo     python "%~dp0editor\editor.py"
pause
goto :eof

:ERR
echo.
echo Editor exited with an error. See the message above.
pause
goto :eof
