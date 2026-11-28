@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo =========================================================
echo   AGENTE DOLAR - AUTOMACAO MAPS SCRAPER + WHATSAPP
echo   Painel disponivel em: http://localhost:8000
echo =========================================================
start "" "http://localhost:8000"
.\venv\Scripts\python.exe app\main.py
pause
