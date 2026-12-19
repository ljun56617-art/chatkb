@echo off
chcp 65001 >nul

echo ================================
echo   ChatKB 开机自启 — 安装
echo ================================
echo.

REM 实际工作交给 PowerShell —— batch 处理嵌套变量和中文路径太脆弱
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$projectDir = '%~dp0'.TrimEnd('\');" ^
  "$icon = Join-Path $projectDir 'icon.ico';" ^
  "$pythonw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source;" ^
  "if (-not $pythonw) {" ^
  "  $py = (Get-Command python -ErrorAction SilentlyContinue).Source;" ^
  "  if ($py) { $candidate = Join-Path (Split-Path $py) 'pythonw.exe'; if (Test-Path $candidate) { $pythonw = $candidate } }" ^
  "}" ^
  "if (-not $pythonw) { Write-Host '[错误] 找不到 pythonw.exe，请确认 Python 已安装' -ForegroundColor Red; exit 1 }" ^
  "Write-Host \"Python: $pythonw\"; Write-Host \"项目: $projectDir\"; Write-Host '';" ^
  "$shell = New-Object -ComObject WScript.Shell;" ^
  "$startup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\ChatKB服务.lnk';" ^
  "$s1 = $shell.CreateShortcut($startup);" ^
  "$s1.TargetPath = $pythonw;" ^
  "$s1.Arguments = ('\"' + (Join-Path $projectDir 'service.pyw') + '\"');" ^
  "$s1.WorkingDirectory = $projectDir;" ^
  "if (Test-Path $icon) { $s1.IconLocation = $icon };" ^
  "$s1.WindowStyle = 7;" ^
  "$s1.Description = 'ChatKB 后台知识库服务';" ^
  "$s1.Save();" ^
  "Write-Host '[OK] 开机自启:' $startup;" ^
  "$desktop = Join-Path $env:USERPROFILE 'Desktop\打开ChatKB.lnk';" ^
  "$s2 = $shell.CreateShortcut($desktop);" ^
  "$s2.TargetPath = $pythonw;" ^
  "$s2.Arguments = ('\"' + (Join-Path $projectDir 'desktop.py') + '\"');" ^
  "$s2.WorkingDirectory = $projectDir;" ^
  "if (Test-Path $icon) { $s2.IconLocation = $icon };" ^
  "$s2.Description = 'ChatKB 知识库窗口';" ^
  "$s2.Save();" ^
  "Write-Host '[OK] 桌面快捷方式:' $desktop"

if errorlevel 1 (
    echo.
    echo 安装失败。
    pause
    exit /b 1
)

echo.
echo ================================
echo   安装完成！
echo ================================
echo.
echo   - 下次开机后 ChatKB 自动在后台启动（无窗口）
echo   - 需要打开界面时双击桌面 [打开ChatKB] 图标
echo   - Claude Code 可以直接通过 http://127.0.0.1:8765 写入
echo.
pause
