@echo off
cd /d "%~dp0"
python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul || (echo Python 3.11 or later is required: https://www.python.org & pause & exit /b 1)
python -c "import fastapi, uvicorn, multipart, dotenv, httpx, sklearn, pymupdf, pptx, docx, openpyxl, olefile" 2>nul || python -m pip install -r requirements.txt || (echo Could not install the required packages. Check the internet connection. & pause & exit /b 1)
set PORT=%1
if "%PORT%"=="" set PORT=8020
python run.py %PORT% --open
pause
