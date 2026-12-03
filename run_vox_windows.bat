@echo off
cd /d "%~dp0"
set SITES=vox
python -m pip install -q -r requirements.txt
python doomsday_watch.py --loop 15
pause
