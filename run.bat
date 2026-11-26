@echo off
rem Start the studio natively on Windows. First run creates a virtual environment.
cd /d %~dp0
if not exist .venv ( py -3 -m venv .venv || python -m venv .venv )
call .venv\Scripts\activate.bat
set PYTHONUTF8=1
pip install -q -r requirements.txt
python launch.py --server.port 8501
