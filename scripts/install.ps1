# Creates the two nightly Windows tasks and a desktop icon for the dashboard.
#   powershell -ExecutionPolicy Bypass -File scripts\install.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -Remove
param([switch]$Remove)
$ErrorActionPreference = "Stop"

$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root ".venv\Scripts\pythonw.exe"
$icon = Join-Path ([Environment]::GetFolderPath("Desktop")) "Job Hunter Starter.lnk"
$tasks = @(
    @{ Name = "JobHunter Starter Nightly"; At = "1:00AM"; Args = "-m jobhunter.nightly"; Hours = 3 },
    @{ Name = "JobHunter Starter Submit"; At = "3:30AM"; Args = "-m jobhunter.nightly --submit-only"; Hours = 1 }
)

if ($Remove) {
    foreach ($t in $tasks) {
        if (Get-ScheduledTask -TaskName $t.Name -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $t.Name -Confirm:$false }
    }
    if (Test-Path $icon) { Remove-Item $icon }
    "Removed the tasks and the desktop icon. Your files were not touched."
    exit
}

if (-not (Test-Path $python)) { throw "No .venv found. Follow the setup steps in README.md first." }
& (Join-Path $root ".venv\Scripts\python.exe") -c "import sys; from jobhunter import setup; p = setup.unfinished(); print(*p, sep='\n'); sys.exit(bool(p))"
if ($LASTEXITCODE) { throw "Finish the setup first: .venv\Scripts\python -m jobhunter.setup" }

foreach ($t in $tasks) {
    $action = New-ScheduledTaskAction -Execute $python -Argument $t.Args -WorkingDirectory $root
    $trigger = New-ScheduledTaskTrigger -Daily -At $t.At
    $settings = New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit (New-TimeSpan -Hours $t.Hours)
    Register-ScheduledTask -TaskName $t.Name -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    "Task '$($t.Name)' runs daily at $($t.At)"
}

$link = (New-Object -ComObject WScript.Shell).CreateShortcut($icon)
$link.TargetPath = $python
$link.Arguments = "-m jobhunter.local"
$link.WorkingDirectory = $root
$link.Save()
"Desktop icon created: $icon"
