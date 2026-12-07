@echo off
rem Save the report-site upload key on this PC (user environment variable). The key is hidden while typing.
rem Run this on the situation-room server PC. Then stop the server and start it again with ops\start_server_with_keys.ps1.
setlocal
cd /d "%~dp0.."
echo ============================================================
echo   Report site upload key - REPORT_UPLOAD_KEY
echo   (type or paste the key shown once at the end of report_site\deploy.bat)
echo ============================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set_key.ps1" REPORT_UPLOAD_KEY
echo.
echo Done. Restart the server so it picks up the key.
pause
