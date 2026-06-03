@echo off
echo Starting all services...

start "Chroma DB" cmd /k "cd /d "%~dp0backend_algo" && conda activate fastapi && chroma run --path ./data_vector_db --host localhost --port 8002"
timeout /t 3 /nobreak >nul

start "Algo Layer" cmd /k "cd /d "%~dp0backend_algo" && conda activate fastapi && uvicorn main:app --port 8001"
timeout /t 2 /nobreak >nul

start "Backend" cmd /k "cd /d "%~dp0backend" && conda activate fastapi && uvicorn main:app --port 8000"
timeout /t 2 /nobreak >nul

start "Frontend" cmd /k "cd /d "%~dp0frontend" && npm run dev"

echo All services started!
