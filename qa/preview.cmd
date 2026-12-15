@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ERRORLEVEL="
title Nautical - Isolated preview
echo Nautical runs offline in this computer's prepared virtual machine.
echo Shut down the guest to close it. All session changes are discarded.
echo.
if "%~1"=="install" goto installer
if exist "%~dp0VM login.txt" type "%~dp0VM login.txt"
echo.
"%SystemRoot%\System32\wsl.exe" -d NauticalBuilder -u shipyard --cd /home/shipyard/nautical-preview --exec /usr/bin/bash ./preview.sh desktop
goto finished
:installer
"%SystemRoot%\System32\wsl.exe" -d NauticalBuilder -u shipyard --cd /home/shipyard/nautical-preview --exec /usr/bin/bash ./preview.sh install
:finished
if not "%errorlevel%"=="0" (
    echo.
    echo Preview could not start or stopped unexpectedly. See the message above.
    pause
    exit /b 1
)
exit /b 0
