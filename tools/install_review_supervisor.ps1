param(
    [Parameter(Mandatory=$true)][string]$Python,
    [Parameter(Mandatory=$true)][string]$Repository,
    [Parameter(Mandatory=$true)][string]$Database,
    [Parameter(Mandatory=$true)][string]$ArchiveRoot,
    [string]$TaskName = 'BakingMoney Work Recovery'
)
$ErrorActionPreference = 'Stop'
# Explicit deployment command, never run automatically by start.py or a review.
$pythonPath = (Resolve-Path -LiteralPath $Python).Path
$repoPath = (Resolve-Path -LiteralPath $Repository).Path
$dbPath = (Resolve-Path -LiteralPath $Database).Path
$archivePath = (Resolve-Path -LiteralPath $ArchiveRoot).Path
$scriptPath = Join-Path $repoPath 'tools\review_supervisor.py'
if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) { throw 'Supervisor script missing' }
foreach ($value in @($pythonPath, $scriptPath, $dbPath, $archivePath)) {
    if ($value.Contains('"')) { throw 'Unexpected quote in task path' }
}
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) { throw 'Task already exists; inspect it before updating' }
$arguments = '"{0}" --database "{1}" --archive-root "{2}"' -f $scriptPath, $dbPath, $archivePath
$action = New-ScheduledTaskAction -Execute $pythonPath -Argument $arguments -WorkingDirectory $repoPath
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 1)
# Interactive account is explicit: runs while logged in, including app/browser
# restarts. An always-on service account deployment is a separate operator step.
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal
