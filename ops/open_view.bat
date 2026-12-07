@echo off
rem 상황판의 창 하나만 전체화면(앱 창)으로 엽니다. 큐브·다른 모니터에 창별로 하나씩 띄울 때 씁니다.
rem   사용법: open_view.bat 창이름 [모니터 가로위치] [sound]
rem     창이름   map(경보 지도)  queue(지역별 위험도)  incidents(사건 알림)  feed(제보 피드)  manual(수동 제보 입력)
rem     가로위치 창을 띄울 모니터의 왼쪽 시작 위치(픽셀). 첫 모니터=0, 오른쪽 둘째 모니터가 1920 폭이면 1920, 셋째는 3840 ...
rem     sound    마지막에 sound 를 붙이면 그 창에서 경보음도 켭니다 (창마다 소리가 겹치지 않게 보통은 한 곳에서만)
rem   예)  open_view.bat map 0
rem        open_view.bat incidents 1920 sound
rem   끝내려면 그 창에서 Alt+F4.   open_view.bat check map  으로 열지 않고 찾은 브라우저만 확인할 수 있습니다.
rem   키오스크(--kiosk)는 쓰지 않습니다: 네이버 지도 같은 새 창이 같은 창의 숨은 탭으로 열려 상황판으로 돌아올 수 없었음.
rem   앱 전체화면(--app --start-fullscreen)은 새 창이 닫기(X) 버튼 있는 별도 창으로 뜨고, 설정(간단히/자세히 등)도 남습니다.
setlocal
set VIEW=%1
set X=%2
set SND=%3
if /i "%1"=="check" set VIEW=%2& set X=0& set CHECK=1
if "%VIEW%"=="" goto usage
if /i not "%VIEW%"=="map" if /i not "%VIEW%"=="queue" if /i not "%VIEW%"=="incidents" if /i not "%VIEW%"=="feed" if /i not "%VIEW%"=="manual" goto usage
if "%X%"=="" set X=0
if /i "%X%"=="sound" set SND=sound& set X=0

set URL=http://localhost:8080/?view=%VIEW%
if /i "%SND%"=="sound" set URL=%URL%^&sound=1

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
if defined CHECK (
  echo 사용할 브라우저: %BROWSER%
  echo 열 주소: %URL%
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
rem 창마다 따로 프로필을 써야 서로 섞이지 않고 각자 지정한 모니터 위치에서 전체화면으로 뜹니다.
start "" "%BROWSER%" "--app=%URL%" --start-fullscreen --window-position=%X%,0 --autoplay-policy=no-user-gesture-required --user-data-dir="%LOCALAPPDATA%\jebotalk-view-%VIEW%" --no-first-run --disable-session-crashed-bubble --disable-infobars
exit /b 0

:usage
echo 사용법: open_view.bat 창이름 [모니터 가로위치] [sound]
echo   창이름: map  queue  incidents  feed  manual
echo   예: open_view.bat map 0        open_view.bat incidents 1920 sound
pause
exit /b 1
