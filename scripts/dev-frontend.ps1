# Local Job Agent - Frontend Server Launcher
# Starts the Vite frontend dev server on 127.0.0.1:5173

$ProjectRoot = $PSScriptRoot | Split-Path -Parent
$FrontendDir = Join-Path $ProjectRoot "frontend"
$ScriptName = "dev-frontend.ps1"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Local Job Agent - Frontend Server" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# Check if Node.js is available (use absolute path)
$NodePath = Join-Path $ProjectRoot "frontend\node_modules\.bin"
if (-not (Test-Path "$NodePath\node.exe")) {
    # Try global node first
    if (Get-Command node -ErrorAction SilentlyContinue) {
        Write-Host "Using global Node.js: $(node --version)" -ForegroundColor Gray
        $NodeExecutable = "node"
    } else {
        Write-Host "ERROR: Node.js not found!" -ForegroundColor Red
        Write-Host "Please install Node.js 20+ from https://nodejs.org/" -ForegroundColor Yellow
        exit 1
    }
} else {
    $NodeExecutable = Join-Path "$NodePath\node.exe"
    Write-Host "Using local Node.js: $(& $NodeExecutable --version)" -ForegroundColor Gray
}

# Check if frontend dependencies are installed
if (-not (Test-Path "$FrontendDir\node_modules")) {
    Write-Host ""
    Write-Host "[1/2] Installing frontend dependencies..." -ForegroundColor Yellow
    
    Set-Location $FrontendDir
    npm install
    Set-Location $ProjectRoot
} else {
    Write-Host "[1/2] Frontend dependencies already installed." -ForegroundColor Green
}

# Start the frontend dev server using npm run dev (more reliable than direct binary)
Write-Host ""
Write-Host "[2/2] Starting Vite dev server..." -ForegroundColor Yellow
Write-Host "  Binding to: http://127.0.0.1:5173" -ForegroundColor Green
Write-Host ""

Set-Location $FrontendDir
# Use npm run dev which is more reliable than direct binary execution
Start-Process powershell -ArgumentList "-NoProfile","-ExecutionPolicy","Bypass","-Command","{ cd '$PWD'; npm run dev -- --host 127.0.0.1 --port 5173 }" -WindowStyle Hidden
Write-Host "Frontend server started in background." -ForegroundColor Green
