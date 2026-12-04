# First run after cloning (Windows PowerShell):  powershell -ExecutionPolicy Bypass -File .\setup.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -q -r backend\requirements.txt
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
Set-Location backend
if (-not (Test-Path data\osm\kyzylorda.json.gz)) {
    ..\.venv\Scripts\python.exe -m app.routing.import_osm
    if ($LASTEXITCODE -ne 0) { throw "OpenStreetMap import failed" }
}
..\.venv\Scripts\python.exe -m alembic upgrade head
if ($LASTEXITCODE -ne 0) { throw "database migration failed" }
Write-Host "Ready. Start: .\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --port 8080"
