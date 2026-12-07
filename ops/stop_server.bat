@echo off
rem 서버를 끕니다 (서버 창과 서버 프로그램을 모두 종료). 상황판 브라우저 창은 그대로 둡니다.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_server.ps1"
timeout /t 3 /nobreak >nul
netstat -ano | findstr ":8080 " | findstr LISTENING >nul
if %errorlevel%==0 (
  echo 아직 서버가 켜져 있습니다. 이 파일을 한 번 더 실행하거나 서버 창의 X 를 눌러 닫으세요.
) else (
  echo 서버를 껐습니다.
)
if /i not "%1"=="nopause" timeout /t 5 >nul
