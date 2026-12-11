@echo off
chcp 65001 >nul
cd /d %~dp0
rem Usage: run_riot.bat --riot-id "YourName#JP1"
rem Match JSONs are saved to .\riot-data by default (override with --outdir).
py -3 riot_fetch.py %*
pause
