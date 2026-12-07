@echo off
rem install_autostart.bat 이 등록한 자동 실행과 백업 예약을 지웁니다. (이미 켜진 서버는 그대로이니 서버 창을 닫아 끄세요)
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\jebotalk-alert.bat" 2>nul && echo 로그인 시 자동 실행을 해제했습니다.
schtasks /Delete /TN "JebotalkAlert-Backup" /F >nul 2>&1 && echo 백업 예약을 해제했습니다.
pause
