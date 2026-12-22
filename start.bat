@echo off
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo 缺少项目虚拟环境，请按 README 创建 .venv 并安装依赖。
  pause
  exit /b 1
)
".venv\Scripts\python.exe" run.py
if errorlevel 1 (
  echo 启动未完成，请查看上面的错误说明。
  pause
)
