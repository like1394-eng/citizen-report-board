@echo off
rem Make a TEST report in the temp folder (same steps as the real one: reference template, Hangul fit, Hangul PDF).
rem Does not overwrite data\reports and does not upload. If a Hangul "allow access" box appears, take a screenshot first.
cd /d "%~dp0.."
chcp 65001 >nul
py -3.12 tools\test_report_temp.py %*
pause
