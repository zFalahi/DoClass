# Installs DocClass: creates .venv, installs dependencies, creates .env.
# Run from anywhere:  powershell -ExecutionPolicy Bypass -File scripts\install.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python 3.10+ is required: https://www.python.org/downloads/ (tick 'Add python.exe to PATH')."
}
$version = & python -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ([version]$version -lt [version]"3.10") { throw "Python 3.10+ is required (found $version)." }

if (-not (Test-Path ".venv")) { python -m venv .venv }
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install --upgrade pip --quiet
& $py -m pip install -r requirements.txt --quiet
& $py -m pip install -e . --no-deps --quiet

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env - edit it to choose your model (see DEPLOY.md, step 3)."
}
Write-Host "DocClass is installed. Start it with: scripts\start.ps1"
