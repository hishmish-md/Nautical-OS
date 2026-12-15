@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ERRORLEVEL="
title Nautical - Local GPU console
echo Nautical - Local GPU console
echo.
echo Close the Nautical virtual machine before using the GPU.
echo This uses the NVIDIA GPU through the prepared Arch WSL environment.
echo The session is temporary. Keep private information out of prompts.
echo.
"%SystemRoot%\System32\choice.exe" /c LFX /n /m "Choose [L] Light 3B, [F] Full 7B, or [X] Exit. "
if "%errorlevel%"=="1" goto light
if "%errorlevel%"=="2" goto full
exit /b 0
:light
set "TIER=light"
goto launch
:full
set "TIER=full"
:launch
"%SystemRoot%\System32\wsl.exe" -d NauticalBuilder -u shipyard --cd /opt/nautical/gpu-console --exec /usr/bin/env -i PATH=/usr/bin HOME=/home/shipyard TERM=xterm-256color /usr/bin/bash --noprofile --norc ./start.sh %TIER%
if "%errorlevel%"=="0" exit /b 0
echo.
echo GPU console stopped. See the message above.
pause
exit /b 1
