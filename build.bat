@echo off
rem Uso: build.bat [Win32|Android64] [Debug|Release]
setlocal
set PLAT=%~1
if "%PLAT%"=="" set PLAT=Win32
set CFG=%~2
if "%CFG%"=="" set CFG=Debug

call "C:\Program Files (x86)\Embarcadero\Studio\37.0\bin\rsvars.bat"
if errorlevel 1 (
  echo rsvars.bat nao encontrado > "%~dp0build_log.txt"
  exit /b 1
)

msbuild "%~dp0DgxChat.dproj" /t:Build /p:Config=%CFG% /p:Platform=%PLAT% /v:minimal /nologo > "%~dp0build_log.txt" 2>&1
if errorlevel 1 (
  echo Build FAILED - veja build_log.txt
  exit /b 1
)
findstr /i /c:"does not support command line" "%~dp0build_log.txt" >nul
if not errorlevel 1 (
  echo NAO VALIDADO - esta edicao do RAD Studio nao compila por linha de comando. Compile pela IDE.
  exit /b 2
)
echo Build OK
endlocal
