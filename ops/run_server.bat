@echo off
title 제보톡 경보 서버 - 이 창을 닫으면 서버가 꺼집니다
rem 서버를 켜 두는 스크립트. 서버가 꺼지면 10초 뒤 자동으로 다시 켭니다. 이 창을 닫으면 서버도 꺼집니다.
cd /d "%~dp0.."
if not exist logs mkdir logs
set PYTHONUTF8=1

rem 이미 켜져 있으면 두 번 켜지 않는다 (8080 포트를 config.yaml 에서 바꿨다면 아래 숫자도 같이 바꾸세요)
netstat -ano | findstr ":8080 " | findstr LISTENING >nul
if %errorlevel%==0 (
  echo 서버가 이미 켜져 있습니다. 이 창을 닫아도 됩니다.
  timeout /t 5 >nul
  exit /b 0
)

rem 파이썬이 여러 개 깔려 있을 수 있다(새 버전이 기본이 되면 패키지가 없어 서버가 안 켜진다). 서버에 필요한 패키지가 있는 파이썬을 골라 쓴다.
set "PY="
for %%C in ("py -3.12" "py -3.13" "py -3.11" "py -3.10" "python") do (
  if not defined PY (
    %%~C -c "import uvicorn, starlette, yaml" >nul 2>&1 && set "PY=%%~C"
  )
)
if not defined PY (
  echo [%date% %time%] 서버에 필요한 패키지가 있는 파이썬을 찾지 못했습니다. ops\setup_new_pc.bat 을 실행하세요.>> logs\server.log
  echo 필요한 패키지가 있는 파이썬을 찾지 못했습니다. ops\setup_new_pc.bat 을 실행하세요.
  timeout /t 15 >nul
  exit /b 1
)
echo [%date% %time%] 사용하는 파이썬: %PY%>> logs\server.log

:loop
for %%F in (logs\server.log) do if %%~zF GTR 10485760 move /y logs\server.log logs\server.old.log >nul
echo [%date% %time%] server starting>> logs\server.log
%PY% run.py >> logs\server.log 2>&1
echo [%date% %time%] server exited, code %errorlevel%. restarting in 10s>> logs\server.log
timeout /t 10 /nobreak >nul
goto loop
