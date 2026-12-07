@echo off
rem 바탕화면에 바로가기 3개를 만듭니다: 서버 켜기 / 상황판 열기 / 서버 끄기
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0create_shortcuts.ps1"
if /i not "%1"=="nopause" pause
