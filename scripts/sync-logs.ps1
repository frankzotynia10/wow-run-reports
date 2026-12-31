<#
.SYNOPSIS
Copies new World of Warcraft combat logs from this PC to the server that runs WoW run reports.

.DESCRIPTION
Run it once with -Install to have Windows run it every five minutes, without a window. Each time, it looks for combat
logs that changed since it last copied them. A log is copied once the game has stopped writing to it for a while, which
is what happens when you leave a dungeon with an addon that turns logging off, or once the game is closed. So a run
costs one copy, and the review arrives a few minutes after the run.

It uses scp and ssh, which come with Windows 10 and 11, and needs an SSH key that the server accepts without asking for
a password. The log is copied under another name and renamed when it is complete, so the server never reads half a file.
Nothing on this PC is changed or deleted.

.EXAMPLE
.\sync-logs.ps1 -Target wow@myserver:/srv/wow-run-reports/logs -Install

.EXAMPLE
.\sync-logs.ps1 -Remove
#>
[CmdletBinding()]
param(
    # Where the logs go: user@server:/folder
    [string]$Target,
    # The game's Logs folder
    [string]$LogDir = 'D:\battle.net\World of Warcraft\_forever_\Logs',
    # Seconds a log must have been left alone before it is copied while the game is running
    [int]$QuietSeconds = 120,
    # Logs older than this are never copied, so the first run doesn't send your whole history
    [int]$MaxAgeDays = 3,
    # Set up the scheduled task with these settings, and copy once right away
    [switch]$Install,
    # Take the scheduled task away again
    [switch]$Remove,
    # For tests: other programs in place of scp and ssh, and another folder for the notes
    [string]$Scp = 'scp.exe',
    [string]$Ssh = 'ssh.exe',
    [string]$StateDir = (Join-Path $env:LOCALAPPDATA 'WoW run reports sync')
)

$ErrorActionPreference = 'Stop'
$TaskName = 'WoW run reports log sync'

function Write-Note([string]$Text) {
    New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
    $file = Join-Path $StateDir 'sync.log'
    if ((Test-Path $file) -and (Get-Item $file).Length -gt 200KB) { Move-Item -Force $file "$file.old" }
    Add-Content -Path $file -Value ("{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $Text)
    Write-Host $Text
}

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed the scheduled task '$TaskName'."
    exit 0
}

if ($Target -notmatch '^(?<login>[^@:\s]+@[^@:\s]+):(?<folder>/[^\s''"]*)$') {
    Write-Host 'Give -Target as user@server:/folder, for example wow@myserver:/srv/wow-run-reports/logs'
    exit 2
}
$Login, $Folder = $Matches.login, $Matches.folder.TrimEnd('/')

if ($Install) {
    if (-not (Test-Path $LogDir)) { Write-Host "The log folder $LogDir doesn't exist. Give it with -LogDir."; exit 2 }
    # conhost --headless runs PowerShell with no window at all, so nothing flashes over the game.
    $arguments = '--headless powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -Target "{1}" -LogDir "{2}" -QuietSeconds {3} -MaxAgeDays {4}' -f `
        $PSCommandPath, $Target, $LogDir, $QuietSeconds, $MaxAgeDays
    $action = New-ScheduledTaskAction -Execute 'conhost.exe' -Argument $arguments
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    Write-Host "Windows now runs this every five minutes as '$TaskName'. Copying once now, to see that it works:"
}

$stateFile = Join-Path $StateDir 'sent.json'
$sent = @{}
if (Test-Path $stateFile) {
    try { (Get-Content -Raw $stateFile | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $sent[$_.Name] = $_.Value } } catch { $sent = @{} }
}

if (-not (Test-Path $LogDir)) { Write-Note "The log folder $LogDir can't be opened."; exit 1 }
$playing = [bool](Get-Process -Name 'Wow*' -ErrorAction SilentlyContinue)
$now = Get-Date
$failed = $false
$logs = Get-ChildItem -Path $LogDir -Filter 'WoWCombatLog-*.txt' -File |
    Where-Object { $_.Name -match '^WoWCombatLog-\d{6}_\d{6}\.txt$' -and $_.LastWriteTime -gt $now.AddDays(-$MaxAgeDays) } |
    Sort-Object Name
foreach ($log in $logs) {
    $mark = '{0}|{1}' -f $log.Length, $log.LastWriteTimeUtc.Ticks
    if ($sent[$log.Name] -eq $mark) { continue }
    if ($playing -and ($now - $log.LastWriteTime).TotalSeconds -lt $QuietSeconds) { continue }    # still being written
    $part = "$Folder/$($log.Name).part"
    & $Scp -q -p -o BatchMode=yes -o ConnectTimeout=15 $log.FullName "${Login}:$part"
    if ($LASTEXITCODE -eq 0) {
        & $Ssh -o BatchMode=yes -o ConnectTimeout=15 $Login "mv -f '$part' '$Folder/$($log.Name)'"
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Note "Could not copy $($log.Name) to the server (exit code $LASTEXITCODE). It is tried again next time."
        $failed = $true
        break    # the server is probably away: no point in trying the others
    }
    $sent[$log.Name] = $mark
    Write-Note ("Copied {0} ({1:N0} MB)." -f $log.Name, ($log.Length / 1MB))
}

# Forget logs that are gone or too old to be looked at again.
$known = @{}
foreach ($log in $logs) { if ($sent.ContainsKey($log.Name)) { $known[$log.Name] = $sent[$log.Name] } }
New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
$known | ConvertTo-Json | Set-Content -Path $stateFile -Encoding UTF8
if ($failed) { exit 1 }
exit 0
