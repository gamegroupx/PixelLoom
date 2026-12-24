@echo off
rem 启动 PixelLoom（本地服务 + 预览页 + 本地素材库）
setlocal
cd /d "%~dp0"

set "PY="
if defined PIXELLOOM_PYTHON set "PY=%PIXELLOOM_PYTHON%"
if not defined PY if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY set "PY=python"

"%PY%" -c "import fastapi, uvicorn, numpy, PIL" >nul 2>nul
if errorlevel 1 (
  echo.
  echo Python environment with dependencies not found.
  echo Run this first:   python install.py
  echo.
  pause
  exit /b 1
)

"%PY%" -m pixelloom serve --open
if errorlevel 1 pause
