@echo off
setlocal
set "PYTHONEXE="
for %%V in (314 313 312 311 310) do if not defined PYTHONEXE if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set "PYTHONEXE=%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
if defined PYTHONEXE (
  "%PYTHONEXE%" -I "%~dp0companion.py"
) else (
  echo Python 3.10 to 3.14 was not found in the per-user installation folder.
  echo Open operator.html for offline control or see START-HERE.txt.
)
echo.
pause
