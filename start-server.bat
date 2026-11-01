@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto launch

echo 未找到 .venv，首次使用将自动创建虚拟环境并安装依赖（需要联网，GPU 版约 6 GB，请耐心等待）。
set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY (
  where py >nul 2>nul && set "PY=py -3"
)
if not defined PY (
  echo 找不到 Python。请先安装 Python 3.10 或更高版本并勾选 Add to PATH。
  goto fail
)
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
  echo Python 版本过低，需要 3.10 或更高版本。
  goto fail
)

set "REQ=requirements.txt"
where nvidia-smi >nul 2>nul
if not errorlevel 1 (
  set "REQ=requirements-gpu.txt"
  echo 检测到 NVIDIA 显卡，安装 GPU 版依赖。
) else (
  echo 未检测到 NVIDIA 显卡，安装 CPU 版依赖。
)

%PY% -m venv .venv
if errorlevel 1 goto setup_failed
".venv\Scripts\python.exe" -m pip install -r "%REQ%"
if errorlevel 1 goto setup_failed
goto launch

:setup_failed
echo 依赖安装失败，已删除未完成的 .venv，请检查网络后重新运行 start-server.bat。
if exist ".venv" rmdir /s /q ".venv"
goto fail

:launch
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0.project-launcher\server.ps1" -Action Start
if errorlevel 1 goto fail
exit /b 0

:fail
echo.
echo Start failed. See .local-server logs.
if /i not "%PROJECT_LAUNCHER_NONINTERACTIVE%"=="1" pause
exit /b 1
