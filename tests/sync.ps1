# Tries scripts/sync-logs.ps1 with stand-ins for scp and ssh. Run: powershell -File tests/sync.ps1
$ErrorActionPreference = 'Stop'
$work = Join-Path ([IO.Path]::GetTempPath()) ("wrr-sync-" + [guid]::NewGuid().ToString('N'))
$logs, $server, $state = "$work\Logs", "$work\server", "$work\state"
New-Item -ItemType Directory -Force -Path $logs, $server, $state | Out-Null
$env:STUB_DIR = $server
$env:STUB_FAIL = ''

# scp: the last two arguments are the file and user@server:/folder/name
Set-Content "$work\scp.ps1" @'
if ($env:STUB_FAIL) { exit 1 }
$from, $to = $args[-2], $args[-1]
if ($to -notmatch '^wow@myserver:/srv/logs/(.+\.part)$') { exit 3 }
Copy-Item $from (Join-Path $env:STUB_DIR $Matches[1])
exit 0
'@
# ssh: the last argument is the command for the server
Set-Content "$work\ssh.ps1" @'
if ($env:STUB_FAIL) { exit 1 }
if ($args[-1] -notmatch "^mv -f '/srv/logs/(.+)' '/srv/logs/(.+)'$") { exit 3 }
Move-Item -Force (Join-Path $env:STUB_DIR $Matches[1]) (Join-Path $env:STUB_DIR $Matches[2])
exit 0
'@

function Sync {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\..\scripts\sync-logs.ps1" -Target 'wow@myserver:/srv/logs' `
        -LogDir $logs -Scp "$work\scp.ps1" -Ssh "$work\ssh.ps1" -StateDir $state | Out-Null
    return $LASTEXITCODE
}
function Assert($ok, $what) { if (-not $ok) { Write-Host "FAILED: $what"; exit 1 } else { Write-Host "ok: $what" } }

Set-Content "$logs\WoWCombatLog-010530_200000.txt" 'one'
Set-Content "$logs\WoWCombatLog-010130_200000.txt" 'old'
(Get-Item "$logs\WoWCombatLog-010130_200000.txt").LastWriteTime = (Get-Date).AddDays(-10)
Set-Content "$logs\notes.txt" 'not a log'

Assert ((Sync) -eq 0) 'the first run works'
Assert ((Get-ChildItem $server).Name -join ',' -eq 'WoWCombatLog-010530_200000.txt') 'only the new combat log is copied, under its own name'
$first = (Get-Item "$server\WoWCombatLog-010530_200000.txt").LastWriteTimeUtc
Start-Sleep -Seconds 2
Assert ((Sync) -eq 0) 'the second run works'
Assert ((Get-Item "$server\WoWCombatLog-010530_200000.txt").LastWriteTimeUtc -eq $first) 'a log that did not change is not copied again'

Add-Content "$logs\WoWCombatLog-010530_200000.txt" 'two'
$env:STUB_FAIL = '1'
Assert ((Sync) -eq 1) 'a server that is away is reported'
Assert ((Get-Content "$server\WoWCombatLog-010530_200000.txt").Count -eq 1) 'and nothing changed there'
$env:STUB_FAIL = ''
Assert ((Sync) -eq 0) 'the next run works again'
Assert ((Get-Content "$server\WoWCombatLog-010530_200000.txt").Count -eq 2) 'and brings the log that grew'
Assert (-not (Get-ChildItem $server -Filter *.part)) 'no half files are left'
Assert ((Get-Content "$logs\WoWCombatLog-010530_200000.txt").Count -eq 2) 'the log on the PC is untouched'

& powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\..\scripts\sync-logs.ps1" -Target 'myserver' -LogDir $logs | Out-Null
Assert ($LASTEXITCODE -eq 2) 'a target without a folder is refused'
Remove-Item -Recurse -Force $work
Write-Host 'All good.'
exit 0    # not the 2 of the last try, which a runner would take for the result
