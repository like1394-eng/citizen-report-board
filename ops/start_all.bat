@echo off
rem 서버(작은 창으로)를 켜고, 필요하면 상황판도 엽니다.   사용법: start_all.bat [dashboard]
start "제보톡 경보 서버" /min cmd /c "%~dp0run_server.bat"
if /i "%1"=="dashboard" start "" /min cmd /c "%~dp0open_dashboard.bat"
