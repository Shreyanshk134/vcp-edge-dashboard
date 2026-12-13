@echo off
title VCP Edge Local Dashboard
echo ======================================================
echo   VCP Edge - Local NSE Stock Scanner ^& VCP Backtester
echo ======================================================
if not exist venv (
    echo Creating Python virtual environment...
    python -m venv venv
)
call venv\Scripts\activate.bat
echo Installing / verifying requirements...
pip install -r requirements.txt --quiet
echo Starting local web server at http://127.0.0.1:8000 ...
python app.py
pause
