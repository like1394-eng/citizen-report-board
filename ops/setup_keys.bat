@echo off
rem API 키 8개를 이 PC에 저장합니다 (사용자 환경변수). 입력하는 키는 화면에 보이지 않습니다. 그냥 Enter 를 누르면 건너뜁니다(이미 저장된 키는 그대로 유지).
rem   키 메모 파일(API키.txt)은 이 PC로 옮기지 말고, 각 사이트 마이페이지에서 복사해서 붙여넣으세요 (붙여넣기: 마우스 오른쪽 클릭).
setlocal
cd /d "%~dp0.."
echo ============================================================
echo   API 키 저장 - 8개
echo   입력한 키는 화면에 보이지 않습니다. 건너뛰려면 그냥 Enter.
echo ============================================================
echo.
echo [1/8] Claude AI 판독 - ANTHROPIC_API_KEY
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set_key.ps1" ANTHROPIC_API_KEY
echo [2/8] 기상청 특보·태풍·지진 (공공데이터포털) - KMA_API_KEY
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set_key.ps1" KMA_API_KEY
echo [3/8] 기상청 API허브 레이더·강수 - KMA_HUB_KEY
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set_key.ps1" KMA_HUB_KEY
echo [4/8] 긴급재난문자·산불 (재난안전데이터) - SAFETYDATA_KEY
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set_key.ps1" SAFETYDATA_KEY
echo [5/8] 도로 돌발상황 (재난안전데이터) - SAFETYDATA_TRAFFIC_KEY
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set_key.ps1" SAFETYDATA_TRAFFIC_KEY
echo [6/8] 산사태 예보 (재난안전데이터) - SAFETYDATA_LANDSLIDE_KEY
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set_key.ps1" SAFETYDATA_LANDSLIDE_KEY
echo [7/8] 도로 CCTV 영상 (국가교통정보센터 its.go.kr, 'CCTV 화상자료' 체크) - ITS_API_KEY
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set_key.ps1" ITS_API_KEY
echo [8/8] 브이월드 장소·주소 검색 (vworld.kr 마이페이지) - VWORLD_KEY
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set_key.ps1" VWORLD_KEY
echo.
echo 저장이 끝났습니다. 서버를 새로 켜면 적용됩니다 (이미 켜져 있었다면 껐다가 다시 켜세요).
if /i not "%1"=="nopause" pause
