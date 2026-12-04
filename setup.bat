@echo off
setlocal
rem Prefer the Python executable available on this machine, then fall back to
rem the Windows launcher for installations that provide Python 3.11/3.12.
where python3 >nul 2>&1
if not errorlevel 1 python3 -m venv .venv
if not exist .venv\Scripts\python.exe py -3.13 -m venv .venv
if not exist .venv\Scripts\python.exe py -3.12 -m venv .venv
if not exist .venv\Scripts\python.exe py -3.11 -m venv .venv
if not exist .venv\Scripts\python.exe echo Could not create a supported Python environment & exit /b 1
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 echo Dependency installation failed & exit /b 1
if not exist data mkdir data
if not exist data\images mkdir data\images
echo Setup complete.
