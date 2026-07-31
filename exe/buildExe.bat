@echo off
setlocal

cd /d "%~dp0\.."
set "STENCIL_PYTHON=%CD%\.venv\Scripts\python.exe"

if not exist "%STENCIL_PYTHON%" (
    echo Environnement .venv introuvable. Lancez d'abord startStencil.bat.
    pause
    exit /b 1
)

"%STENCIL_PYTHON%" -m pip install pyinstaller
if errorlevel 1 exit /b 1

"%STENCIL_PYTHON%" -m PyInstaller --noconfirm --clean ^
    --distpath "%CD%\exe" ^
    --workpath "%CD%\exe\build" ^
    "%CD%\exe\startStencil.spec"

if errorlevel 1 exit /b 1

for /f %%H in ('powershell -NoProfile -Command "(Get-FileHash -Algorithm SHA256 '%CD%\exe\startStencil.exe').Hash"') do (
    >"%CD%\exe\startStencil.sha256" echo %%H *startStencil.exe
)

echo.
echo Executable cree : %CD%\exe\startStencil.exe
pause
