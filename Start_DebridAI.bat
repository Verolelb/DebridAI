@echo off
setlocal
chcp 65001 >nul
title DebridAI - chat et code avec modeles locaux

rem Application locale : chat et agent de code dans un dossier.
rem Elle lance elle-meme llama-server sur le modele choisi (port 9951).
rem Voir README.md pour l'installation (llama-server et fichiers .gguf).

set "APP=%~dp0studio"
set "VENV=%APP%\.venv"
set "PY=%VENV%\Scripts\python.exe"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo ============================================================
echo   DebridAI - chat et code, modeles en local
echo ============================================================
echo.

where python >nul 2>&1
if errorlevel 1 (
  echo [erreur] Python introuvable dans le PATH.
  echo          Installe Python 3.10 ou plus depuis https://www.python.org/downloads/
  echo          puis relance ce fichier.
  pause
  exit /b 1
)

if not exist "%PY%" (
  echo [1/4] Creation de l'environnement Python dedie ^(une seule fois^)...
  python -m venv "%VENV%"
  if errorlevel 1 goto :fail
) else (
  echo [1/4] Environnement Python deja present.
)

"%PY%" -c "import requests, ddgs, pypdf, reportlab" >nul 2>&1
if errorlevel 1 (
  echo [2/4] Installation des dependances ^(requests, ddgs, pypdf, reportlab^)...
  "%PY%" -m pip install --disable-pip-version-check -q -r "%APP%\requirements.txt"
  if errorlevel 1 goto :fail
) else (
  echo [2/4] Dependances OK.
)

"%PY%" -c "import faster_whisper" >nul 2>&1
if errorlevel 1 (
  echo [3/4] Installation de la dictee locale ^(faster-whisper, ~300 Mo^)...
  "%PY%" -m pip install --disable-pip-version-check -q -r "%APP%\requirements-stt.txt"
  if errorlevel 1 echo [info] Dictee non installee : l'application fonctionne sans le micro.
) else (
  echo [3/4] Dictee locale OK.
)

echo [4/4] Demarrage de DebridAI sur http://127.0.0.1:9950
echo.
echo   Le modele choisi se charge au demarrage ^(30 a 60 s selon la carte^).
echo   Modeles : place tes fichiers .gguf dans le dossier "models" du projet.
echo   llama-server : place-le dans "llama-prism" ^(voir README.md^).
echo   Si un autre serveur LLM occupe deja la carte graphique, ferme-le d'abord.
echo   Le navigateur s'ouvre automatiquement. Ctrl+C pour arreter.
echo.
"%PY%" "%APP%\server.py"
goto :done

:fail
echo.
echo [erreur] Installation impossible. Verifie Python et la connexion Internet.
echo         Installation manuelle : "%PY%" -m pip install -r "%APP%\requirements.txt"
pause

:done
echo.
pause
