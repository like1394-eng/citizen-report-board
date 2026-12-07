@echo off
rem Register the Hancom automation security module (no "allow access" prompt when reports are made).
rem First download and unzip the FilePathCheckerModule from the Hancom developer site.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_hwp_security.ps1" %*
pause
