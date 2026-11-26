# Local Job Agent - Launcher with Browser Auto-Open
# Starts both servers and opens the browser automatically

$ProjectRoot = $PSScriptRoot | Split-Path -Parent
$ScriptName = "start_with_browser.ps1"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Starting Local Job Agent (with Browser)" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# Start backend server in a new window
Write-Host "[Backend] Starting FastAPI server on http://127.0.0.1:8000..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "& { cd '$ProjectRoot'; .\scripts\dev-backend.ps1 }"

# Start frontend dev server in a new window
Write-Host "[Frontend] Starting Vite dev server on http://127.0.0.1:5173..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "& { cd '$ProjectRoot'; .\scripts\dev-frontend.ps1 }"

# Wait a moment for servers to initialize, then open browser
Write-Host ""
Write-Host "Opening browser in 3 seconds..." -ForegroundColor Gray
Start-Sleep -Seconds 3

# Open the frontend URL in default browser
$browser = Get-ChildItem $env:APPDATA | Where-Object { $_.Name -match 'Microsoft\.Edge' -or $_.Name -match 'Google\ Chrome' } | Select-Object -First 1
if ($browser) {
    Write-Host "Opening http://127.0.0.1:5173 in default browser..." -ForegroundColor Gray
    Start-Process "http://127.0.0.1:5173"
} else {
    # Fallback to explorer with URL
    Write-Host "Opening http://127.0.0.1:5173 in default browser..." -ForegroundColor Gray
    Start-Process "http://127.0.0.1:5173"
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Application Running!" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Backend: http://127.0.0.1:8000" -ForegroundColor White
Write-Host "API Docs: http://127.0.0.1:8000/docs" -ForegroundColor White
Write-Host "Frontend: http://127.0.0.1:5173" -ForegroundColor White
Write-Host ""
