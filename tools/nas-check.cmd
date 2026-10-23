@echo off
rem Windows launcher for tools\nas-check.sh, works from cmd and PowerShell.
rem Uses Git Bash explicitly: plain "bash" in PowerShell is WSL, which has no ssh aliases nas-sl and dgx-sl.
setlocal
set "GITBASH=%ProgramFiles%\Git\bin\bash.exe"
if not exist "%GITBASH%" set "GITBASH=%ProgramFiles(x86)%\Git\bin\bash.exe"
if not exist "%GITBASH%" set "GITBASH=%LocalAppData%\Programs\Git\bin\bash.exe"
if not exist "%GITBASH%" goto :nogit
"%GITBASH%" "%~dp0nas-check.sh" %*
exit /b %ERRORLEVEL%

:nogit
echo Git for Windows with Git Bash is required: https://git-scm.com/download/win
exit /b 2
