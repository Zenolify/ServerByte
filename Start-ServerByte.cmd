@echo off
setlocal
cd /d "%~dp0" || exit /b 1
where py >nul 2>&1
if errorlevel 1 (
  python -c "import sys, pathlib, tkinter, subprocess; exe = pathlib.Path(sys.executable).with_name('pythonw.exe'); sys.version_info >= (3,10) or sys.exit(1); pathlib.Path('ServerByte.pyw').is_file() or sys.exit(1); subprocess.Popen([str(exe), 'ServerByte.pyw'])"
) else (
  py -3 -c "import sys, pathlib, tkinter, subprocess; exe = pathlib.Path(sys.executable).with_name('pythonw.exe'); sys.version_info >= (3,10) or sys.exit(1); pathlib.Path('ServerByte.pyw').is_file() or sys.exit(1); subprocess.Popen([str(exe), 'ServerByte.pyw'])"
)
if not errorlevel 1 exit /b 0
echo Check Python 3.10+, pythonw.exe and Tcl/Tk, or use Console-ServerByte.cmd.
pause
exit /b 1
