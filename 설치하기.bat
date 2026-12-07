@echo off
rem 서버 PC에서 처음 한 번 실행합니다. 파이썬 설치 - 키 저장 - 패키지 설치·점검 - 바탕화면 바로가기까지 한 번에 합니다.
rem 이 파일이 들어 있는 폴더가 프로그램 폴더입니다 (C:\jebotalk-alert 처럼 짧은 경로를 권합니다).
setlocal
cd /d "%~dp0"
echo ============================================================
echo   제보톡 경보 시스템 - 서버 PC 설치
echo   폴더: %CD%
echo ============================================================
echo.

echo [1/4] 파이썬 확인
set PYOK=0
py -3.12 --version >nul 2>&1 && set PYOK=1
if "%PYOK%"=="0" python -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>&1 && set PYOK=1
if "%PYOK%"=="1" (
  echo   [OK] 파이썬이 이미 있습니다.
) else (
  if exist installers\python-3.12.10-amd64.exe (
    echo   파이썬 3.12 를 설치합니다. 잠시 걸립니다. ^(관리자 권한은 필요 없습니다^)
    start /wait "" installers\python-3.12.10-amd64.exe /passive InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0
    echo   [OK] 파이썬 설치를 마쳤습니다.
  ) else (
    echo   [X] 파이썬이 없고 installers 폴더에 설치 파일도 없습니다. https://www.python.org 에서 3.12 를 설치한 뒤 다시 실행하세요.
    pause
    exit /b 1
  )
)
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PATH=%LOCALAPPDATA%\Programs\Python\Python312;%LOCALAPPDATA%\Programs\Python\Python312\Scripts;%PATH%"

echo.
echo [2/4] API 키 저장
choice /c YN /m "  지금 API 키 6개를 입력할까요 (이미 저장했다면 N)"
if not errorlevel 2 call ops\setup_keys.bat nopause

echo.
echo [3/4] 패키지 설치와 점검
call ops\setup_new_pc.bat nopause

echo.
echo [4/4] 바탕화면 바로가기
call ops\create_shortcuts.bat nopause

echo.
echo ============================================================
echo   설치가 끝났습니다. 위에 [X] 표시가 없는지 확인하세요.
echo   바탕화면의 "제보톡 서버 켜기" 를 눌러 서버를 켜고,
echo   "제보톡 상황판 열기" 로 상황판을 여세요.
echo   자세한 순서: 00_서버설치_안내.md
echo ============================================================
pause
