@echo off
rem 윈도우에 로그인하면 서버가 자동으로 켜지게 하고, 매일 새벽 3시에 백업하도록 등록합니다. (관리자 권한 불필요)
rem   install_autostart.bat              서버만 자동 실행
rem   install_autostart.bat dashboard    서버 + 상황판 전체화면까지 자동 실행
rem 되돌리려면 uninstall_autostart.bat
setlocal
set STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
set TARGET=%~dp0start_all.bat
set LAUNCHER=%STARTUP%\jebotalk-alert.bat

> "%LAUNCHER%" echo @echo off
>> "%LAUNCHER%" echo rem jebotalk-alert 자동 실행 (ops\install_autostart.bat 이 만든 파일)
if /i "%1"=="dashboard" (
  >> "%LAUNCHER%" echo call "%TARGET%" dashboard
) else (
  >> "%LAUNCHER%" echo call "%TARGET%"
)
echo 로그인 시 자동 실행 등록: %LAUNCHER%

schtasks /Create /TN "JebotalkAlert-Backup" /SC DAILY /ST 03:00 /TR "cmd /c cd /d \"%~dp0..\" && python tools\backup.py" /F >nul
if %errorlevel%==0 (echo 매일 03:00 백업 등록 완료) else (echo 백업 예약 등록 실패 - tools\backup.py 를 직접 실행하세요)
echo.
echo 다음 로그인부터 자동으로 켜집니다. 지금 바로 켜려면 start_all.bat 을 실행하세요.
pause
