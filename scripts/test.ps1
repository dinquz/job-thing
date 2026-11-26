# Local Job Agent - Test Runner
# Runs backend unit and integration tests

$ProjectRoot = $PSScriptRoot | Split-Path -Parent
$ScriptName = "test.ps1"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Running Tests for Local Job Agent" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# Check if virtual environment is activated
if (-not (Test-Path "$ProjectRoot\.venv\Scripts\Activate.ps1")) {
    Write-Host "ERROR: Virtual environment not found!" -ForegroundColor Red
    Write-Host "Please run .\scripts\setup.ps1 first." -ForegroundColor Yellow
    exit 1
}

# Activate virtual environment
Write-Host "[1/2] Activating virtual environment..." -ForegroundColor Gray
& "$ProjectRoot\.venv\Scripts\Activate.ps1"

$pythonVersion = python --version
Write-Host "Python: $pythonVersion" -ForegroundColor Gray

# Run tests
Write-Host ""
Write-Host "[2/2] Running backend tests..." -ForegroundColor Yellow
Write-Host ""

python -m pytest tests/ -v --tb=short
