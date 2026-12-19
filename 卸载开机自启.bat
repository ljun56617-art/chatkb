@echo off
chcp 65001 >nul

echo ================================
echo   ChatKB 开机自启 — 卸载
echo ================================
echo.

set "STARTUP_LNK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\ChatKB服务.lnk"
set "DESKTOP_LNK=%USERPROFILE%\Desktop\打开ChatKB.lnk"

if exist "%STARTUP_LNK%" (
    del "%STARTUP_LNK%"
    echo [已删除] 开机自启快捷方式
) else (
    echo [跳过] 开机自启快捷方式不存在
)

if exist "%DESKTOP_LNK%" (
    del "%DESKTOP_LNK%"
    echo [已删除] 桌面快捷方式
) else (
    echo [跳过] 桌面快捷方式不存在
)

echo.
echo 提示：本脚本不会停止当前正在运行的服务。
echo       如需立即停止，请运行 [停止ChatKB.bat]。
echo.
pause
