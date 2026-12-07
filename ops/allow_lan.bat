@echo off
rem [선택] 같은 사내망의 다른 PC에서 상황판(8080)에 접속할 수 있게 윈도우 방화벽을 엽니다. 관리자 권한으로 실행하세요.
rem 주의: 상황판에는 로그인이 없어서, 이 PC에 접속할 수 있는 사람은 '발령'·'오탐 처리'도 누를 수 있습니다. 사내망에서만 쓰세요.
rem 닫으려면: netsh advfirewall firewall delete rule name="jebotalk-alert"
net session >nul 2>&1
if not %errorlevel%==0 (
  echo 관리자 권한이 필요합니다. 이 파일을 마우스 오른쪽 버튼 - 관리자 권한으로 실행 하세요.
  pause
  exit /b 1
)
netsh advfirewall firewall add rule name="jebotalk-alert" dir=in action=allow protocol=TCP localport=8080 remoteip=localsubnet profile=private,domain
echo.
echo 같은 사내망(서브넷)의 PC만 접속할 수 있도록 열었습니다. 접속 주소 예: http://이PC의주소:8080
echo 이 PC의 주소는 아래 IPv4 주소입니다.
ipconfig | findstr /i "IPv4"
pause
