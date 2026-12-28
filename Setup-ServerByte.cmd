@echo off
setlocal
cd /d "%~dp0" || exit /b 1
where py >nul 2>&1
if errorlevel 1 (
  python -c "import sys, tkinter; sys.exit(sys.version_info < (3,10))" >nul 2>&1
  if errorlevel 1 goto missing
  python setup_wizard.py
) else (
  py -3 -c "import sys, tkinter; sys.exit(sys.version_info < (3,10))" >nul 2>&1
  if errorlevel 1 goto missing
  py -3 setup_wizard.py
)
if errorlevel 1 pause
exit /b
:missing
echo ServerByte setup requires Python 3.10 or newer with Tcl/Tk.
echo Check your Python installation at https://www.python.org/downloads/windows/
echo Nothing has been installed or changed.
pause
exit /b 1
