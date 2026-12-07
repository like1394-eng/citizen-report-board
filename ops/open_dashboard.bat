@echo off
rem 상황판을 전체화면(앱 창)으로 엽니다. 서버가 준비될 때까지 기다린 뒤 열고, 경보음은 자동으로 켭니다.
rem   끝내려면 Alt+F4.   사용법: open_dashboard.bat [check]   (check: 열지 않고 찾은 브라우저만 보여 줌)
rem   키오스크(--kiosk)는 쓰지 않습니다: 네이버 지도 같은 새 창이 같은 창의 숨은 탭으로 열려 상황판으로 돌아올 수 없었음.
rem   앱 전체화면(--app --start-fullscreen)은 새 창이 닫기(X) 버튼 있는 별도 창으로 뜨고, 설정(간단히/자세히 등)도 남습니다.
setlocal
set URL=http://localhost:8080/?sound=1

set BROWSER=
if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" set "BROWSER=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" set "BROWSER=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "BROWSER=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "BROWSER=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if "%BROWSER%"=="" (
  echo Edge 또는 Chrome 을 찾지 못했습니다. 브라우저에서 %URL% 을 직접 여세요.
  pause
  exit /b 1
)
if /i "%1"=="check" (
  echo 사용할 브라우저: %BROWSER%
  exit /b 0
)

rem 서버가 준비될 때까지 최대 2분 기다림
set /a TRY=0
:wait
curl -s -o nul http://localhost:8080/api/state && goto ready
set /a TRY+=1
if %TRY% GEQ 60 echo 서버가 응답하지 않습니다. 먼저 run_server.bat 을 켜세요. & pause & exit /b 1
timeout /t 2 /nobreak >nul
goto wait

:ready
rem 별도 프로필을 써야 이미 열린 브라우저와 섞이지 않고 전체화면으로 뜹니다. 소리 자동 재생을 허용합니다.
start "" "%BROWSER%" "--app=%URL%" --start-fullscreen --autoplay-policy=no-user-gesture-required --user-data-dir="%LOCALAPPDATA%\jebotalk-dashboard" --no-first-run --disable-session-crashed-bubble --disable-infobars
