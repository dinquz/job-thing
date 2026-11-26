# Local Job Agent - Development Launcher
# Starts both backend and frontend servers in separate console windows

$ProjectRoot = $PSScriptRoot | Split-Path -Parent
$ScriptName = "dev.ps1"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Starting Local Job Agent Dev Servers" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# Start backend server in a new window
Write-Host "[Backend] Starting FastAPI server on http://127.0.0.1:8000..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "& { cd '$ProjectRoot'; .\scripts\dev-backend.ps1 }"

# Start frontend dev server in a new window
Write-Host "[Frontend] Starting Vite dev server on http://127.0.0.1:5173..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "& { cd '$ProjectRoot'; .\scripts\dev-frontend.ps1 }"

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Servers Starting..." -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Backend: http://127.0.0.1:8000" -ForegroundColor White
Write-Host "API Docs: http://127.0.0.1:8000/docs" -ForegroundColor White
Write-Host "Frontend: http://127.0.0.1:5173" -ForegroundColor White
Write-Host ""
Write-Host "Press Ctrl+C in each console window to stop a server." -ForegroundColor Gray
Write-Host ""
