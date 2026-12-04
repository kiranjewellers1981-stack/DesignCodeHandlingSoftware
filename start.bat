@echo off
if not exist .venv\Scripts\python.exe echo Run setup.bat first. & exit /b 1
.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1 --browser.gatherUsageStats false
