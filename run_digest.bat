@echo off
REM Launcher za Science Digest -- dvoklik (ali bliznjica na Desktopu).
REM Orkestrator se sam re-exec-a s Pythonom iz conda okolja `science_digest`,
REM zato tu zadosca kateri koli python na PATH.

cd /d "%~dp0"

if "%ANTHROPIC_API_KEY%"=="" (
    echo [!] ANTHROPIC_API_KEY ni nastavljen.
    echo     Enkrat pozeni:  setx ANTHROPIC_API_KEY "sk-..."
    echo     in odpri nov terminal / ponovno zazeni.
    pause
    exit /b 1
)

python Pipeline\0_run_science_digest.py --email timon.jeretic77@gmail.com %*

echo.
echo === Koncano (izhodna koda %ERRORLEVEL%) ===
pause
