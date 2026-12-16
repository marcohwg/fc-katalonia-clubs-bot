@echo off
cd /d "%~dp0"
echo Hole Spiele von EA und speichere Vorschau-Bilder (es wird NICHTS gepostet)...
echo.
where py >nul 2>nul
if %errorlevel%==0 (py -3 statistik_pc.py --vorschau) else (python statistik_pc.py --vorschau)
if exist vorschau_spielbericht.png start "" vorschau_spielbericht.png
if exist vorschau_tagesupdate.png start "" vorschau_tagesupdate.png
echo.
pause
