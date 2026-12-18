@echo off
setlocal
chcp 65001 >nul
title DebridAI - construction du .exe

rem Construit "DebridAI-Portable-<version>.exe" (fenetre native, un seul fichier) a la
rem racine du projet, a cote des modeles .gguf. C'est la version portable :
rem au premier lancement, il cree models\ et llama-prism\ avec leur README.

set "APP=%~dp0studio"
set "VENV=%APP%\.venv"
set "PY=%VENV%\Scripts\python.exe"
set "PYTHONUTF8=1"

echo ============================================================
echo   Construction de DebridAI-Portable-<version>.exe
echo ============================================================
echo.

if not exist "%PY%" (
  echo [1/3] Creation de l'environnement Python...
  python -m venv "%VENV%"
  if errorlevel 1 goto :fail
  "%PY%" -m pip install --disable-pip-version-check -q -r "%APP%\requirements.txt"
  if errorlevel 1 goto :fail
) else (
  echo [1/3] Environnement Python deja present.
)

echo [2/3] Installation de PyInstaller et pywebview...
"%PY%" -m pip install --disable-pip-version-check -q pywebview pyinstaller pillow
if errorlevel 1 goto :fail

echo [3/3] Compilation ^(1 a 3 minutes^)...
pushd "%APP%"
"%PY%" -m PyInstaller --noconfirm --clean DebridAI.spec
if errorlevel 1 goto :fail
popd

copy /y "%APP%\dist\DebridAI-Portable-*.exe" "%~dp0" >nul
if errorlevel 1 goto :fail

echo.
echo Termine : DebridAI-Portable-<version>.exe a la racine du projet.
echo Double-clique dessus pour ouvrir DebridAI (version portable).
echo.
pause
exit /b 0

:fail
popd 2>nul
echo.
echo [erreur] La construction a echoue. Lis les messages ci-dessus.
echo         La version .bat reste utilisable : Start_DebridAI.bat
pause
exit /b 1
