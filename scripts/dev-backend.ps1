# Local Job Agent - Backend Server Launcher
# Starts the FastAPI backend on 127.0.0.1:8000

$ProjectRoot = $PSScriptRoot | Split-Path -Parent
$ScriptName = "dev-backend.ps1"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Local Job Agent - Backend Server" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# Check if virtual environment exists (use absolute path)
$VenvPath = Join-Path $ProjectRoot ".venv"
if (-not (Test-Path "$VenvPath\Scripts\python.exe")) {
    Write-Host "ERROR: Virtual environment not found at $VenvPath!" -ForegroundColor Red
    Write-Host "Please run .\scripts\setup.ps1 first." -ForegroundColor Yellow
    exit 1
}

# Use venv Python directly (no activation needed for single command)
$PythonExecutable = Join-Path $VenvPath "Scripts\python.exe"

# Check if port 8000 is already in use
Write-Host "[1/2] Checking port availability..." -ForegroundColor Gray
try {
    $tcpTest = Test-NetConnection -ComputerName 127.0.0.1 -Port 8000 -InformationLevel Quiet -ErrorAction SilentlyContinue
    if ($tcpTest) {
        Write-Host "WARNING: Port 8000 is already in use!" -ForegroundColor Yellow
        
        # Try to find and kill the process using port 8000
        $processId = (Get-NetTCPConnection -LocalPort 8000 -ErrorAction SilentlyContinue | Where-Object { $_.State -eq 'Listen' } | Select-Object -ExpandProperty OwningProcess) -ne 0
        
        if ($processId) {
            try {
                Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
                Write-Host "Killed process using port 8000" -ForegroundColor Green
            } catch {
                Write-Host "Could not kill process on port 8000. Please close any running backend servers manually." -ForegroundColor Red
                exit 1
            }
        } else {
            Write-Host "Port appears to be in TimeWait state, waiting..." -ForegroundColor Yellow
            Start-Sleep -Seconds 2
        }
    }
} catch {
    # Test failed or timed out, port should be free
}

# Get Python version using full path
$pythonVersion = & $PythonExecutable --version
Write-Host "Python: $pythonVersion" -ForegroundColor Gray

# Set environment variable to disable Cython (Windows compatibility)
$env:SQLALCHEMY_DISABLE_CYTHON="1"

# Start the backend server using venv Python directly (in hidden window)
Write-Host ""
Write-Host "[2/2] Starting FastAPI server..." -ForegroundColor Yellow
Write-Host "  Binding to: http://127.0.0.1:8000" -ForegroundColor Green
Write-Host ""

# Start backend in a hidden window using venv Python directly
Start-Process powershell -ArgumentList "-NoProfile","-ExecutionPolicy","Bypass","-Command","{ cd '$ProjectRoot'; env:SQLALCHEMY_DISABLE_CYTHON='1'; & '$PythonExecutable' -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload }" -WindowStyle Hidden
Write-Host "Backend server started in background." -ForegroundColor Green
