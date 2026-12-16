@echo off
setlocal
set "PROJECT=%~dp0project"
if not exist "%PROJECT%\gate\x86\windows\HANDOFF.md" (
  echo This launcher needs the POSITRON checkout in the project folder.
  echo See START-HERE.txt. Start.cmd works without the checkout.
  goto failed
)

set "CODEXEXE="
for /f "delims=" %%I in ('powershell.exe -NoLogo -NoProfile -NonInteractive -Command "(Get-AppxPackage -Name OpenAI.Codex).InstallLocation"') do if exist "%%I\app\resources\codex.exe" set "CODEXEXE=%%I\app\resources\codex.exe"
if not defined CODEXEXE for %%I in (codex.exe) do set "CODEXEXE=%%~$PATH:I"
if not defined CODEXEXE (
  echo Codex CLI was not found. See START-HERE.txt for the desktop app.
  goto failed
)
if /i "%~1"=="--check" goto check
echo Starting a new local Codex chat for the ThinkPad USB experiment.
"%CODEXEXE%" -C "%PROJECT%" "Read gate/x86/windows/HANDOFF.md. Confirm which host and Git revision you are running on, then guide the physical boot experiment one observation at a time."
if errorlevel 1 goto failed
exit /b 0

:check
"%CODEXEXE%" -C "%PROJECT%" --version
if errorlevel 1 exit /b 1
"%CODEXEXE%" -C "%PROJECT%" login status
exit /b %errorlevel%

:failed
if /i not "%~1"=="--check" pause
exit /b 1
