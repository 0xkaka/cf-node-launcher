@echo off
chcp 65001 >nul
setlocal
set "DIR=%~dp0"
set "PORT=%~1"
if "%PORT%"=="" set "PORT=8787"

echo [cf-node-launcher] 正在启动本地可视化控制台: http://127.0.0.1:%PORT%
echo [cf-node-launcher] 提示: 纯本机运行，不保存任何 Cloudflare Token；关闭本窗口即可停止服务。
echo.

where py >nul 2>nul
if %errorlevel%==0 (
    start "" /b cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:%PORT%"
    py -3 "%DIR%server.py" --host 127.0.0.1 --port %PORT%
    goto :eof
)

where python >nul 2>nul
if %errorlevel%==0 (
    start "" /b cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:%PORT%"
    python "%DIR%server.py" --host 127.0.0.1 --port %PORT%
    goto :eof
)

echo [错误] 未检测到 Python 3.9+。请先从 https://www.python.org/downloads/ 安装 Python（安装时勾选 Add Python to PATH）。
pause
