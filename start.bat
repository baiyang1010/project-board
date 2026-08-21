@echo off
chcp 65001 >nul
setlocal

rem 项目进度台 - 一键启动
rem 双击本文件即可：自动启动本地服务 + 自动打开浏览器
rem 停止：在本窗口按 Ctrl+C

set PYEXE=%USERPROFILE%\.workbuddy\binaries\python\versions\3.13.12\python.exe
set APP=%USERPROFILE%\project-board
set URL=http://localhost:8777

rem 端口占用检测：若 8777 已有人监听，直接打开浏览器
netstat -ano | findstr ":8777" | findstr LISTENING >nul
if %ERRORLEVEL%==0 (
  echo 检测到 8777 端口已有服务在跑，直接打开浏览器...
  start "" "%URL%"
  exit /b 0
)

rem 切换到应用目录
cd /d "%APP%"

echo 启动本地服务中...（首次启动后会自动打开浏览器 http://localhost:8777）
echo.

rem 启动后等约 2 秒开浏览器
start "" "%URL%"

"%PYEXE%" "%APP%\server.py"

pause
