@echo off
REM Local Job Agent - One-Click Launcher for Windows
REM Double-click this file to start the application locally with reliability checks

powershell -NoProfile -ExecutionPolicy Bypass -Command `
{
    $ProjectRoot = Split-Path -Parent "$PSScriptRoot"
    
    Write-Host "========================================" -ForegroundColor Cyan
    Write-Host "  Local Job Agent Launcher" -ForegroundColor Cyan
    Write-Host "========================================" -ForegroundColor Cyan
    Write-Host ""
    Write-Host "Starting backend server..." -ForegroundColor Yellow
    
    # Start backend in a separate process window (hidden)
    Start-Process powershell -ArgumentList "-NoProfile","-ExecutionPolicy","Bypass","-Command","{ cd '$ProjectRoot'; & '.\scripts\dev-backend.ps1' }" -WindowStyle Hidden
    
    Write-Host "Waiting for backend to be ready..." -ForegroundColor Gray
    Start-Sleep -Seconds 3
    
    # Check if backend is responding
    $maxAttempts = 10
    $attempt = 0
    while ($attempt -lt $maxAttempts) {
        try {
            $response = Invoke-WebRequest -Uri "http://127.0.0.1:8000/docs" -Method GET -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
            Write-Host "Backend is ready at http://127.0.0.1:8000" -ForegroundColor Green
            
            Write-Host ""
            Write-Host "Starting frontend server..." -ForegroundColor Yellow
            Write-Host "Waiting for frontend to be ready..." -ForegroundColor Gray
            
            # Start Vite in a hidden window using npm run dev (more reliable than direct binary)
            $frontendProcess = Start-Process powershell -ArgumentList "-NoProfile","-ExecutionPolicy","Bypass","-Command","{ cd '$ProjectRoot\frontend'; npm run dev -- --host 127.0.0.1 --port 5173 }" -WindowStyle Hidden -PassThru
            Write-Host "Frontend process started: $($frontendProcess.Id)" -ForegroundColor Gray
            
            # Check if frontend is responding
            $maxFrontendAttempts = 10
            $frontendAttempt = 0
            while ($frontendAttempt -lt $maxFrontendAttempts) {
                try {
                    Invoke-WebRequest -Uri "http://127.0.0.1:5173" -Method GET -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
                    Write-Host "Frontend is ready at http://127.0.0.1:5173" -ForegroundColor Green
                    
                    Write-Host ""
                    Write-Host "========================================" -ForegroundColor Cyan
                    Write-Host "  Application Started Successfully!" -ForegroundColor Green
                    Write-Host "========================================" -ForegroundColor Cyan
                    Write-Host ""
                    Write-Host "Backend: http://127.0.0.1:8000/docs" -ForegroundColor White
                    Write-Host "Frontend: http://127.0.0.1:5173" -ForegroundColor White
                    Write-Host ""
                    Write-Host "Press any key to close this window..." -ForegroundColor Gray
                    $null = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown")
                } catch {
                    $frontendAttempt++
                    Start-Sleep -Seconds 1
                }
            }
            
        } catch {
            Write-Host "Failed to connect to backend. Please check the logs." -ForegroundColor Red
            Write-Host "Backend process may have failed to start." -ForegroundColor Yellow
            Start-Sleep -Seconds 2
        }
        
        $attempt++
    }
}
