# Local Job Agent - Start All Servers
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Starting Local Job Agent..." -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$projectRoot = Split-Path -Parent $scriptDir
$venvPython = Join-Path $projectRoot ".venv\Scripts\python.exe"

# Kill any existing processes
Write-Host "[1/4] Stopping any running servers..." -ForegroundColor Yellow
Get-Process | Where-Object {$_.ProcessName -like "*python*" -or $_.ProcessName -like "*node*"} | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2

# Start backend server in background using Start-Job
Write-Host "[2/4] Starting backend server on http://127.0.0.1:8000..." -ForegroundColor Yellow
Set-Location $projectRoot\backend
$job = Start-Job -ScriptBlock { & $venvPython -m uvicorn main:app --host 127.0.0.1 --port 8000 --reload }

# Wait for backend to be ready
Write-Host "Waiting for backend to start..." -ForegroundColor Yellow
for ($i = 1; $i -le 30; $i++) {
    try {
        Invoke-WebRequest -Uri "http://127.0.0.1:8000/api/v1/health" -UseBasicParsing -ErrorAction Stop | Out-Null
        Write-Host "Backend is ready!" -ForegroundColor Green
        break
    } catch {
        Start-Sleep -Seconds 2
        if ($i -eq 30) {
            Write-Host "ERROR: Backend failed to start" -ForegroundColor Red
            exit 1
        }
    }
}

# Start frontend server in background using Start-Job
Write-Host "[3/4] Starting frontend server on http://127.0.0.1:5173..." -ForegroundColor Yellow
Set-Location $projectRoot\frontend
$job2 = Start-Job -ScriptBlock { & npm run dev -- --host 127.0.0.1 --port 5173 }

# Wait for frontend to be ready
Write-Host "Waiting for frontend to start..." -ForegroundColor Yellow
for ($i = 1; $i -le 30; $i++) {
    try {
        Invoke-WebRequest -Uri "http://127.0.0.1:5173/" -UseBasicParsing -ErrorAction Stop | Out-Null
        Write-Host "Frontend is ready!" -ForegroundColor Green
        break
    } catch {
        Start-Sleep -Seconds 2
        if ($i -eq 30) {
            Write-Host "ERROR: Frontend failed to start" -ForegroundColor Red
            exit 1
        }
    }
}

# Open browser
Write-Host "[4/4] Opening application in default browser..." -ForegroundColor Yellow
Start-Sleep -Seconds 2
Start-Process "http://127.0.0.1:5173/"

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Local Job Agent is running!" -ForegroundColor Green
Write-Host "  Backend: http://127.0.0.1:8000" -ForegroundColor White
Write-Host "  Frontend: http://127.0.0.1:5173" -ForegroundColor White
Write-Host "========================================" -ForegroundColor Cyan
