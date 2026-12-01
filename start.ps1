# MakeMoney One-Click Launcher (Windows PowerShell)
Write-Host "Starting MakeMoney Backend (http://127.0.0.1:8000) & Frontend (http://localhost:5173)..." -ForegroundColor Cyan

Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd d:\YeMing\MakeMoney\backend; uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd d:\YeMing\MakeMoney\frontend; npm run dev"

Write-Host "MakeMoney launched! Open http://localhost:5173 in your browser." -ForegroundColor Green
