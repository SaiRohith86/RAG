@echo off
title Enterprise RAG
cd /d %~dp0
where python >nul 2>nul
if errorlevel 1 (
  echo Python not found. Install Python 3.11+ from python.org, then run this again.
  pause
  exit /b 1
)
python start.py %*
pause
