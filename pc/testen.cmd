@echo off
cd /d "%~dp0"
echo Hole Spiele von EA und poste sofort ein Tagesupdate...
echo.
where py >nul 2>nul
if %errorlevel%==0 (py -3 statistik_pc.py --jetzt) else (python statistik_pc.py --jetzt)
echo.
pause
