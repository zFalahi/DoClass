# Starts the DocClass dashboard in the background when you sign in to Windows,
# so automatic email classification keeps running.
# Remove:  Unregister-ScheduledTask -TaskName DocClass -Confirm:$false
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) { throw "Run scripts\install.ps1 first." }

$action = New-ScheduledTaskAction -Execute $pythonw -Argument "-m docclass ui --no-browser" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "DocClass" -Action $action -Trigger $trigger -Settings $settings `
    -Description "DocClass dashboard on http://127.0.0.1:8765" -Force | Out-Null
Start-ScheduledTask -TaskName "DocClass"

Write-Host "DocClass now runs in the background and starts when you sign in."
Write-Host "Open http://127.0.0.1:8765"
