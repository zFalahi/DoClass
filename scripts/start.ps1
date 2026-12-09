# Starts the DocClass dashboard on http://127.0.0.1:8765 (Ctrl+C to stop).
param([switch]$NoBrowser)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "Run scripts\install.ps1 first." }
$cmd = @("-m", "docclass", "ui")
if ($NoBrowser) { $cmd += "--no-browser" }
& $py @cmd
