@echo off
setlocal
set "ERRORLEVEL="
title Nautical - Persistent practice desktop
echo Nautical keeps your practice work in a private WSL virtual disk.
echo This desktop stays offline. Use Shut Down inside the VM before closing.
echo For the initial test account, see VM login.txt in the release folder.
echo.
"%SystemRoot%\System32\wsl.exe" -d NauticalBuilder -u shipyard --cd /home/shipyard/nautical-preview --exec /usr/bin/python -IB ./practice.py run
if "%errorlevel%"=="20" goto offer
if not "%errorlevel%"=="0" goto failed
exit /b 0

:offer
echo.
echo Creation takes time and saves a new working copy. The preview stays separate.
"%SystemRoot%\System32\choice.exe" /c NY /n /m "Create the practice desktop and open it now? [N/Y] "
if not "%errorlevel%"=="2" exit /b 0
"%SystemRoot%\System32\wsl.exe" -d NauticalBuilder -u shipyard --cd /home/shipyard/nautical-preview --exec /usr/bin/python -IB ./practice.py create
if not "%errorlevel%"=="0" goto failed
"%SystemRoot%\System32\wsl.exe" -d NauticalBuilder -u shipyard --cd /home/shipyard/nautical-preview --exec /usr/bin/python -IB ./practice.py run
if "%errorlevel%"=="0" exit /b 0

:failed
echo.
echo Practice could not finish. Read the message above.
echo Keep any incomplete copy for inspection. No automatic reset is available.
pause
exit /b 1
