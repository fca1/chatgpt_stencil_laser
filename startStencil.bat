@echo off
setlocal

cd /d "%~dp0"

set "STENCIL_HOST=127.0.0.1"
set "STENCIL_PYTHON=%~dp0.venv\Scripts\python.exe"

echo.
echo ecStencil - Interface locale
echo ============================
echo.

if not exist "%STENCIL_PYTHON%" (
    echo Creation de l'environnement virtuel Python .venv...
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 -m venv .venv
    ) else (
        python -m venv .venv
    )

    if errorlevel 1 (
        echo.
        echo Erreur : Python est introuvable ou .venv ne peut pas etre cree.
        echo Installez Python 3 puis relancez startStencil.bat.
        pause
        exit /b 1
    )
)

echo Verification des dependances...
"%STENCIL_PYTHON%" -c "import flask, shapely" >nul 2>nul
if errorlevel 1 (
    echo Installation des dependances du projet...
    "%STENCIL_PYTHON%" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo Erreur : installation des dependances impossible.
        pause
        exit /b 1
    )
)

echo Recherche d'un port local disponible...
for /f %%P in ('powershell -NoProfile -ExecutionPolicy Bypass -Command "$stencilAddress = [System.Net.IPAddress]::Parse('127.0.0.1'); foreach ($stencilPort in 8080,8081,8090,5000,5001,5050) { $stencilListener = $null; try { $stencilListener = [System.Net.Sockets.TcpListener]::new($stencilAddress, $stencilPort); $stencilListener.Start(); $stencilListener.Stop(); Write-Output $stencilPort; exit 0 } catch { if ($stencilListener) { $stencilListener.Stop() } } }; Write-Output 8080"') do set "STENCIL_PORT=%%P"

if not defined STENCIL_PORT set "STENCIL_PORT=8080"
set "STENCIL_URL=http://%STENCIL_HOST%:%STENCIL_PORT%/"

echo.
echo Adresse : %STENCIL_URL%
echo Le navigateur va s'ouvrir automatiquement.
echo Utilisez Ctrl+C dans cette fenetre pour arreter le serveur.
echo.

start "" /b powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Sleep -Seconds 2; Start-Process '%STENCIL_URL%'"

"%STENCIL_PYTHON%" app.py --host %STENCIL_HOST% --port %STENCIL_PORT%

echo.
echo Serveur ecStencil arrete.
pause

