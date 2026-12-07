@echo off
rem 새 PC 준비 점검 + 자동 설치. 프로그램 폴더를 새 PC로 옮긴 뒤 이 파일을 더블클릭하세요.
rem   하는 일: 파이썬 확인 - 패키지 설치 - FFmpeg 확인 - API 키 확인 - 설정·기록 확인 - 자체 시험
rem   바꾸는 것: 파이썬 패키지 설치(와 FFmpeg 설치는 물어본 뒤에만). 그 외 PC 설정은 건드리지 않습니다.
rem   사용법: setup_new_pc.bat [nopause]
setlocal
cd /d "%~dp0.."
set FAIL=0
set WARN=0
set NEED=

echo ============================================================
echo   제보톡 경보 시스템 - 새 PC 준비 점검
echo   폴더: %CD%
echo ============================================================
echo.

echo [1/6] 파이썬 확인
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PATH=%LOCALAPPDATA%\Programs\Python\Python312;%LOCALAPPDATA%\Programs\Python\Python312\Scripts;%PATH%"
python --version >nul 2>&1
if errorlevel 1 (
  echo   [X] 파이썬이 없습니다. https://www.python.org 에서 3.10 이상을 설치하세요. 설치 화면에서 "Add Python to PATH"를 꼭 체크하세요.
  set /a FAIL+=1
  set NEED=%NEED% 파이썬 설치
  goto :summary
)
python -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)"
if errorlevel 1 (
  echo   [X] 파이썬 버전이 낮습니다. 3.10 이상이 필요합니다.
  python --version
  set /a FAIL+=1
  set NEED=%NEED% 파이썬 업데이트
  goto :summary
)
for /f "delims=" %%v in ('python --version') do echo   [OK] %%v

echo.
echo [2/6] 파이썬 패키지 설치 - 인터넷 연결이 필요합니다
set REQ=requirements.txt
if exist requirements-lock.txt set REQ=requirements-lock.txt
rem 배포 묶음에 wheels 폴더(미리 받아 둔 패키지)가 있으면 인터넷 없이 거기서 설치한다
set PIPARGS=
if exist wheels (set PIPARGS=--no-index --find-links wheels& echo   wheels 폴더가 있어 인터넷 없이 설치합니다.)
python -m pip install -r %REQ% -q --disable-pip-version-check %PIPARGS%
if errorlevel 1 if /i not "%REQ%"=="requirements.txt" (
  echo   고정 버전 설치에 실패해서 requirements.txt 로 다시 시도합니다.
  python -m pip install -r requirements.txt -q --disable-pip-version-check %PIPARGS%
)
if errorlevel 1 (
  echo   [X] 패키지 설치에 실패했습니다. 인터넷 연결과 사내 프록시 설정을 확인하세요.
  set /a FAIL+=1
  set NEED=%NEED% 패키지 설치
) else (
  echo   [OK] 패키지 설치 완료 ^(%REQ%^)
)

echo.
echo [3/6] FFmpeg 확인 - 영상 제보 판독에 필요합니다
set HAVE_FF=0
where ffmpeg >nul 2>&1 && where ffprobe >nul 2>&1 && set HAVE_FF=1
if "%HAVE_FF%"=="1" (
  echo   [OK] FFmpeg 있음
) else (
  echo   [!] FFmpeg 가 없습니다. 없어도 사진·글은 되지만 영상은 판독하지 못합니다.
  where winget >nul 2>&1
  if not errorlevel 1 (
    choice /c YN /m "  지금 winget 으로 설치할까요"
    if not errorlevel 2 (
      winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements
      echo   설치했다면 이 창을 닫고 새로 열어야 FFmpeg 가 인식됩니다.
    )
  ) else (
    echo   winget 이 없습니다. https://www.gyan.dev/ffmpeg/builds/ 에서 받아 PATH 에 추가하세요.
  )
  set /a WARN+=1
  set NEED=%NEED% FFmpeg
)

echo.
echo [4/6] API 키 확인 - 값은 화면에 표시하지 않습니다
call :checkkey KMA_API_KEY "기상청 특보" KMA
call :checkkey KMA_HUB_KEY "기상청 API허브 레이더·강우" HUB
call :checkkey ANTHROPIC_API_KEY "Claude AI 판독" ANTH
call :checkkey SAFETYDATA_KEY "긴급재난문자·산불 감시" SAFE
call :checkkey SAFETYDATA_TRAFFIC_KEY "교통 돌발상황" SAFE
call :checkkey SAFETYDATA_LANDSLIDE_KEY "산사태 예보" SAFE
call :checkkey ITS_API_KEY "도로 CCTV 영상(국가교통정보센터)" KMA

echo.
echo [5/6] 설정과 기록 확인
if not exist config.yaml if exist config.default.yaml (
  copy /y config.default.yaml config.yaml >nul
  echo   [OK] 기본 설정^(config.default.yaml^)을 config.yaml 로 복사했습니다. 이 PC에 맞게 필요한 값만 고치세요.
)
if exist config.yaml (echo   [OK] config.yaml 있음) else (echo   [X] config.yaml 이 없습니다. 이전 PC에서 복사해 오세요. & set /a FAIL+=1 & set NEED=%NEED% config.yaml)
if exist data\jebotalk.db (
  echo   [OK] 이전 판정 기록^(data\jebotalk.db^)이 있어 이어서 씁니다.
) else (
  echo   [!] 판정 기록이 없습니다. 새로 시작합니다. 이어 쓰려면 이전 PC의 data 폴더를 서버를 끈 상태에서 복사해 오세요.
  set /a WARN+=1
)

echo.
echo [6/6] 자체 시험 - 핵심 기능이 이 PC에서 동작하는지
set TESTFAIL=0
python tests\test_core.py >nul 2>&1 || set TESTFAIL=1
python tests\test_rules_context.py >nul 2>&1 || set TESTFAIL=1
python tests\test_official.py >nul 2>&1 || set TESTFAIL=1
if "%TESTFAIL%"=="0" (
  echo   [OK] 시험 통과
) else (
  echo   [X] 시험 실패. 위 단계에서 빠진 것이 없는지 확인하고, 그래도 안 되면 python tests\test_core.py 를 직접 실행해 오류를 보세요.
  set /a FAIL+=1
  set NEED=%NEED% 자체시험
)

:summary
echo.
echo ============================================================
if %FAIL%==0 (
  echo   결과: 준비 완료 ^(경고 %WARN%개^)
  echo.
  echo   다음 순서로 진행하세요.
  echo    1. 이전 PC의 서버를 끄고, 이전 PC에서 ops\uninstall_autostart.bat 실행
  echo    2. 이 PC에서 ops\start_all.bat dashboard 로 켜서 상황판의 수집·특보·판독 줄 확인
  echo    3. 문제없으면 ops\install_autostart.bat dashboard 로 자동 실행 등록
  echo    ※ 이전 PC와 이 PC를 동시에 켜 두지 마세요 ^(수집·AI 비용이 두 배가 되고 판정 기록이 갈라집니다^)
) else (
  echo   결과: 해야 할 일이 남았습니다 ^(실패 %FAIL%개, 경고 %WARN%개^)
  echo   빠진 것:%NEED%
  echo   해결한 뒤 이 파일을 다시 실행하세요.
)
echo ============================================================
if /i not "%1"=="nopause" pause
exit /b %FAIL%

:checkkey
rem %1 환경변수 이름, %2 용도, %3 임시 표지. 현재 창이나 사용자 환경변수 중 하나라도 있으면 OK
set FOUND=0
if defined %1 set FOUND=1
reg query "HKCU\Environment" /v %1 >nul 2>&1 && set FOUND=1
if "%FOUND%"=="1" (
  echo   [OK] %1 설정됨 - %~2
) else (
  if "%3"=="SAFE" (
    echo   [!] %1 가 없습니다 - %~2 가 꺼진 상태로 시작됩니다. 재난안전데이터 공유플랫폼 마이페이지에서 자료마다 키를 복사해 setx %1 "키값" 후 새로 로그인하세요.
  ) else if "%3"=="HUB" (
    echo   [!] %1 가 없습니다 - %~2 를 못 써서 레이더·강우 겹쳐 보기가 꺼진 채로 시작됩니다. setx %1 "키값" 후 새로 로그인하세요.
  ) else if "%3"=="KMA" (
    echo   [!] %1 가 없습니다 - %~2 연동이 꺼진 상태로 시작됩니다. setx %1 "키값" 후 새로 로그인하세요.
  ) else (
    echo   [!] %1 가 없습니다 - %~2 를 못 써서 키워드 판독으로 동작합니다. setx %1 "키값" 후 새로 로그인하세요.
  )
  set /a WARN+=1
  set NEED=%NEED% %1
)
goto :eof
