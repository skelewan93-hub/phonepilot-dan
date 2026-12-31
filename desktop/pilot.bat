@echo off
cd /d "%~dp0"
if "%~1"=="" (
  python pilot.py --diagnose
  echo.
  echo Examples:
  echo   pilot.bat --mode copilot                 (you approve each move)
  echo   pilot.bat --mode autopilot --goal "Play this game for me"
  echo   pilot.bat --backend browser --url https://poki.com/ --mode autopilot
  echo   pilot.bat --mode copilot --allow-study   (assignment in the browser tab)
  echo   pilot.bat --backend iphone --mode autopilot  (tethered iPhone with WebDriverAgent)
  echo.
  pause
) else (
  python pilot.py %*
)
