@echo off
setlocal DisableDelayedExpansion
py -3 -IB -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if not errorlevel 1 (
    py -3 -IB "%~dp0atlas.py" start --interactive
    goto finished
)
python -IB -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 (
    echo Install Python 3.11 or newer from python.org and try again.
    goto finished
)
python -IB "%~dp0atlas.py" start --interactive
:finished
pause
