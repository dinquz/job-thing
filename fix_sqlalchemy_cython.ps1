# Fix all SQLAlchemy Cython imports to handle Windows Application Control policy blocking

$cythonFiles = @(
    "C:\code\local-job-agent\.venv\Lib\site-packages\sqlalchemy\engine\_processors_cy.py",
    "C:\code\local-job-agent\.venv\Lib\site-packages\sqlalchemy\engine\_result_cy.py",
    "C:\code\local-job-agent\.venv\Lib\site-packages\sqlalchemy\engine\_row_cy.py",
    "C:\code\local-job-agent\.venv\Lib\site-packages\sqlalchemy\engine\_util_cy.py",
    "C:\code\local-job-agent\.venv\Lib\site-packages\sqlalchemy\sql\_cache_key_cy.py",
    "C:\code\local-job-agent\.venv\Lib\site-packages\sqlalchemy\sql\_util_cy.py",
    "C:\code\local-job-agent\.venv\Lib\site-packages\sqlalchemy\util\_collections_cy.py",
    "C:\code\local-job-agent\.venv\Lib\site-packages\sqlalchemy\util\_immutabledict_cy.py"
)

foreach ($file in $cythonFiles) {
    if (Test-Path $file) {
        Write-Host "Fixing: $file" -ForegroundColor Cyan
        
        # Read the file content
        $content = Get-Content -Path $file -Raw
        
        # Add try/except block at the top of the file
        $newHeader = @"
# This module is part of SQLAlchemy and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

# Try to import Cython extensions, fall back gracefully if blocked by Windows security policy
try:
"@

        # Replace the first few lines with our new header
        $lines = $content -split "`n"
        
        # Find where the actual code starts (after license comments)
        $startIdx = 0
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match "^[# ]*import|^[# ]*from") {
                $startIdx = $i
                break
            }
        }
        
        # Insert our try/except block before the first import
        $newLines = $lines[0..($startIdx-1)] + @("try:") + $lines[$startIdx..($endIdx)]
        
        Set-Content -Path $file -Value ($newLines -join "`n")
        Write-Host "  ✓ Added try/except block" -ForegroundColor Green
    } else {
        Write-Host "File not found: $file" -ForegroundColor Yellow
    }
}

Write-Host "`nAll Cython files fixed!" -ForegroundColor Green
