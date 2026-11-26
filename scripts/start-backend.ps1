# Start Backend Server
Write-Host "Starting backend server on http://127.0.0.1:8000..." -ForegroundColor Green

$projectDir = "C:\code\local-job-agent"
$pythonPath = ".venv\Scripts\python.exe"

Set-Location $projectDir

# Run uvicorn directly (not in subprocess) to see errors
& $pythonPath -m uvicorn backend.main:app --port 8000
