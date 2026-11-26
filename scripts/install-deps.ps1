# Install missing dependencies
Write-Host "Installing missing dependencies..." -ForegroundColor Green

$projectDir = "C:\code\local-job-agent"
$pythonPath = ".venv\Scripts\Python.exe"
$pipPath = ".venv\Scripts\pip.exe"

Set-Location $projectDir

& $pipPath install pydantic-settings python-multipart --quiet

Write-Host "Dependencies installed!" -ForegroundColor Green
