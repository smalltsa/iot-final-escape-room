@echo off
rem Play test on this PC: local mock IoTtalk + pygame screen + three campus windows
cd /d "%~dp0"
set PY=%USERPROFILE%\miniconda3\envs\dl\python.exe
start "mock IoTtalk" "%PY%" mock_iottalk.py 9999
ping -n 3 127.0.0.1 >nul
start "CampusCore" "%PY%" core.py
ping -n 3 127.0.0.1 >nul
start "" msedge --new-window "http://127.0.0.1:9999/web/campus.html?room=A"
start "" msedge --new-window "http://127.0.0.1:9999/web/campus.html?room=B"
start "" msedge --new-window "http://127.0.0.1:9999/web/campus.html?room=C"
start "" msedge --new-window "http://127.0.0.1:9999/tree"
echo Started. Press SPACE in the pygame window to begin.
ping -n 6 127.0.0.1 >nul
