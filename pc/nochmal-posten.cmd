@echo off
cd /d "%~dp0"
echo Postet die Spiele, die EA gerade liefert, nochmal als Bilder in den Statistik-Channel.
echo (statistik-daten und /statistik bleiben unveraendert.)
echo.
where py >nul 2>nul
if %errorlevel%==0 (py -3 statistik_pc.py --nochmal) else (python statistik_pc.py --nochmal)
echo.
pause
