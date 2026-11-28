# Local Job Agent - Setup Script
# Creates virtual environment and installs dependencies

param(
    [switch]$SkipVenv,
    [switch]$SkipBackend,
    [switch]$SkipFrontend
)

$ProjectRoot = $PSScriptRoot | Split-Path -Parent
$ScriptName = "setup.ps1"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Local Job Agent - Setup Script" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# Determine Python executable path
if (-not $SkipVenv) {
    Write-Host "[1/3] Setting up Python virtual environment..." -ForegroundColor Yellow
    
    $VenvPath = Join-Path $ProjectRoot ".venv"
    
    if (Test-Path $VenvPath) {
        Write-Host "  Virtual environment already exists at: $VenvPath" -ForegroundColor Green
        
        # Activate the venv
        & "$VenvPath\Scripts\Activate.ps1"
        
        # Check Python version
        $pythonVersion = python --version
        Write-Host "  $pythonVersion" -ForegroundColor Gray
    } else {
        Write-Host "  Creating virtual environment..." -ForegroundColor Gray
        
        # Create venv with asyncio extras for SQLAlchemy
        python -m venv "$VenvPath\Scripts" -p (Get-Command python).Source --Executable
        
        if ($LASTEXITCODE -ne 0) {
            Write-Host "ERROR: Failed to create virtual environment" -ForegroundColor Red
            exit 1
        }
        
        # Activate the venv
        & "$VenvPath\Scripts\Activate.ps1"
        
        # Upgrade pip and install dependencies
        python -m pip install --upgrade pip
        Write-Host "  Installing backend dependencies..." -ForegroundColor Gray
        pip install -e ".[dev,resume]"
    }
    
    Write-Host ""
}

if (-not $SkipBackend) {
    Write-Host "[2/3] Backend setup complete." -ForegroundColor Green
    Write-Host "  To start the backend server, run:" -ForegroundColor Yellow
    Write-Host "    .\scripts\dev-backend.ps1" -ForegroundColor Gray
}

if (-not $SkipFrontend) {
    Write-Host ""
    Write-Host "[3/3] Frontend setup complete." -ForegroundColor Green
    Write-Host "  To start the frontend dev server, run:" -ForegroundColor Yellow
    Write-Host "    .\scripts\dev-frontend.ps1" -ForegroundColor Gray
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Setup Complete!" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Next steps:" -ForegroundColor Yellow
Write-Host "1. Run .\scripts\dev.ps1 to start both servers" -ForegroundColor White
Write-Host "2. Or run them separately using the individual scripts" -ForegroundColor White
Write-Host ""
