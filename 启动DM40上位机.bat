@echo off
chcp 65001 >nul
setlocal
title DM40 Studio — 正点原子 DM40A/B/C 大屏上位机 & AI 协同中枢
cd /d "%~dp0"

set "PY_EXE="
for /f "delims=" %%P in ('where python 2^>nul') do (
    echo %%P | findstr /i "WindowsApps" >nul
    if errorlevel 1 (
        if not defined PY_EXE set "PY_EXE=%%P"
    )
)
if not defined PY_EXE set "PY_EXE=python"

powershell -NoProfile -Command "try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8400/api/health' -UseBasicParsing -TimeoutSec 1; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"
if %errorlevel%==0 (
    start "" "http://127.0.0.1:8400"
    exit /b 0
)

start /min "DM40 Studio Server" "%PY_EXE%" "%~dp0dm40_studio.py"
powershell -NoProfile -Command "for ($i=0; $i -lt 25; $i++) { try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8400/api/health' -UseBasicParsing -TimeoutSec 1; if ($r.StatusCode -eq 200) { break } } catch {}; Start-Sleep -Milliseconds 250 }"
start "" "http://127.0.0.1:8400"
exit /b 0
