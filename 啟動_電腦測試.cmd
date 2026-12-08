@echo off
rem Play test on this PC: mock IoTtalk + relay (phones/iPads) + pygame screen + three campus windows + one hacker phone window
cd /d "%~dp0"
set PY=%USERPROFILE%\miniconda3\envs\dl\python.exe
set IOTTALK=http://127.0.0.1:9999
start "mock IoTtalk" "%PY%" mock_iottalk.py 9999
ping -n 3 127.0.0.1 >nul
start "relay (phones + iPads)" "%PY%" relay.py 8000
start "CampusCore" "%PY%" core.py
ping -n 3 127.0.0.1 >nul
start "" msedge --new-window "http://127.0.0.1:8000/web/campus.html?room=A&debug=1"
start "" msedge --new-window "http://127.0.0.1:8000/web/campus.html?room=B&debug=1"
start "" msedge --new-window "http://127.0.0.1:8000/web/campus.html?room=C&debug=1"
start "" msedge --new-window "http://127.0.0.1:8000/h"
start "" msedge --new-window "http://127.0.0.1:9999/tree"
echo Started. Press SPACE in the pygame window to begin. S = firewall. In a campus window press S = shake.
ping -n 6 127.0.0.1 >nul
