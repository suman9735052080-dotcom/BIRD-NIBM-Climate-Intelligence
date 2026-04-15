@echo off
echo ============================================================
echo   BIRD-NIBM Climate Intelligence v2.0 — BLOCK LEVEL
echo   81 Blocks | 6 Districts | 30-Year ERA5 Real Data
echo   Aurangabad | Sangli | Jalgaon | Gorakhpur | Barabanki | Aligarh
echo ============================================================
echo.
taskkill /f /im streamlit.exe >nul 2>&1
timeout /t 2 /nobreak >nul
echo [1/2] Installing dependencies...
python -m pip install --user -r requirements.txt --quiet --no-warn-script-location
echo [2/2] Launching Dashboard...
echo    URL: http://localhost:8501
echo    Press Ctrl+C to stop.
echo.
python -m streamlit run app.py --server.port 8501 --browser.gatherUsageStats false
pause
