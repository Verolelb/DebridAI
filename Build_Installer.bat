@echo off
setlocal
chcp 65001 >nul
title DebridAI - construction de l'installateur Windows

rem Construit dist_installer\DebridAI-Setup-<version>.exe (Inno Setup 6).
rem Prerequis : Inno Setup 6 (winget install JRSoftware.InnoSetup).
rem L'exe DebridAI-Portable-<version>.exe doit deja etre present a la racine (Build_DebridAI_EXE.bat).

set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
  echo [erreur] Inno Setup 6 introuvable.
  echo          Installe-le avec : winget install JRSoftware.InnoSetup
  echo          puis relance ce fichier.
  pause
  exit /b 1
)

if not exist "%~dp0DebridAI-Portable-*.exe" (
  echo [erreur] DebridAI-Portable-<version>.exe introuvable a la racine.
  echo          Lance d'abord Build_DebridAI_EXE.bat.
  pause
  exit /b 1
)

echo Construction de l'installateur...
pushd "%~dp0installer"
"%ISCC%" DebridAI.iss
if errorlevel 1 (
  popd
  echo [erreur] La construction de l'installateur a echoue.
  pause
  exit /b 1
)
popd
echo.
echo Termine : dist_installer\DebridAI-Setup-<version>.exe
echo.
pause
exit /b 0
