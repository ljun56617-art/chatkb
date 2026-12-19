@echo off
chcp 65001 >nul
echo ================================
echo   ChatKB — Stopping...
echo ================================
echo.
REM service.pyw 是看门狗父进程 + uvicorn 子进程，只杀端口上的子进程会被父进程重新拉起，所以先按命令行把两个都杀掉
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*service.pyw*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; Write-Host ('  stopped pid ' + $_.ProcessId) }"
REM 再兜一下 desktop.py 或手动起的 uvicorn
for /f "tokens=5" %%a in ('netstat -ano ^| findstr "LISTENING" ^| findstr ":8765"') do taskkill /f /pid %%a 2>nul
echo.
echo   ChatKB stopped\!
echo.
pause
