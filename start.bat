@echo off
cd /d "%~dp0"
if not exist .venv (
  echo First run: setting up Python environment...
  python -m venv .venv || goto :err
  .venv\Scripts\python -m pip install -r requirements.txt || goto :err
)
start "" http://localhost:8000
.venv\Scripts\python run.py
goto :eof
:err
echo Setup failed. & pause
