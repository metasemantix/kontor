@echo off
cd /d "%~dp0"
py -3.12 -m kontor %*
if errorlevel 1 pause
