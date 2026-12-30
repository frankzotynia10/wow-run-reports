<#
Installs, uses, updates and removes the built program on this computer, the way a user would. For the build server: it
changes the current user's own installation. Nothing is posted: the webhook is made up and no run ever finishes.
  pwsh tests/installed.ps1 -Setup dist/WoW-run-reports-setup-1.0.0.exe -Older older/dist/WoW-run-reports-setup-0.0.1.exe -Pdf dist/sample.pdf
Older is the installer of the copy that tests/older.py makes.
#>
param([Parameter(Mandatory)][string]$Setup, [Parameter(Mandatory)][string]$Older, [Parameter(Mandatory)][string]$Pdf)
$ErrorActionPreference = 'Stop'
$source = Split-Path $PSScriptRoot
$Setup = (Resolve-Path $Setup).Path
$Older = (Resolve-Path $Older).Path
$app = "$env:LOCALAPPDATA\Programs\WoW run reports"
$user = "$env:LOCALAPPDATA\WoW run reports"
$startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'WoW run reports.lnk'
$programs = [Environment]::GetFolderPath('Programs')
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$work = Join-Path ([IO.Path]::GetTempPath()) "wrr-$PID"
$secret = 'made-up-webhook-secret'
$webhook = "https://discord.com/api/webhooks/1/$secret"

function Assert($ok, $what) {
    if (-not $ok) { throw "FAILED: $what" }
    Write-Host "ok  $what"
}
function Wait-Until([scriptblock]$check, $what, $seconds = 60) {
    for ($i = 0; $i -lt $seconds * 2 -and -not (& $check); $i++) { Start-Sleep -Milliseconds 500 }
    Assert (& $check) $what
}
function Get-App { @(Get-Process WoWRunReports -ErrorAction SilentlyContinue) }
function Install($log, [string[]]$more, $code = 0, $file = $Setup) {
    $p = Start-Process $file (@('/VERYSILENT', '/SUPPRESSMSGBOXES', "/LOG=$work\$log") + $more) -PassThru
    $null = $p.Handle    # without this there is no exit code later
    if (-not $p.WaitForExit(300000)) { throw "FAILED: the installer does not end, see $log" }
    Assert ($p.ExitCode -eq $code) "installer ended with $code ($log)"
    Assert (-not (Select-String -Path "$work\$log" -SimpleMatch -Pattern $secret)) 'the webhook is not in the setup log'
}
function Get-SignIn { (Get-ItemProperty $runKey).WoWRunReports }
function Get-LogCount($text) {
    if (-not (Test-Path "$user\data\wrr.log")) { return 0 }    # a missing file ends the script, whatever ErrorAction says
    @(Select-String -Path "$user\data\wrr.log" -SimpleMatch -Pattern $text).Count
}
function Uninstall {
    $p = Start-Process "$app\unins000.exe" '/VERYSILENT', '/SUPPRESSMSGBOXES' -PassThru
    $p.WaitForExit()
    Wait-Until { -not (Test-Path $app) } 'the program folder is gone'
    Assert (-not (Get-SignIn)) 'the start at sign-in is gone'
    Assert (-not (Test-Path "$programs\Review latest run.lnk")) 'the shortcuts are gone'
    Assert ((Get-App).Count -eq 0) 'the program is not running'
    Assert (Test-Path "$user\config.json") 'the user data is still there'
    Start-Sleep 3    # the uninstaller finishes in a copy of itself
}
function Wrr { & "$app\wrr.exe" @args | Out-Host; $LASTEXITCODE }

if ((Test-Path $app) -or (Test-Path $user)) { throw 'WoW run reports is already installed here. This test would change it.' }
New-Item -ItemType Directory "$work\empty" -Force | Out-Null
try {
    Write-Host "`n== A settings file that is not there"
    Install 'nofile.log' @("/CONFIGFILE=$work\nothing.json") 10
    Assert (Select-String -Path "$work\nofile.log" -SimpleMatch -Pattern 'The settings file was not found') 'the setup log says why'
    Assert (-not (Test-Path "$user\config.json")) 'no settings were made up'

    Write-Host "`n== First installation"
    python "$source\tests\make_sample.py" "$work\sample"
    if ($LASTEXITCODE) { throw 'FAILED: no sample' }
    @{ log_dir = "$work\empty".Replace('\', '/'); discord_webhook_url = $webhook; claude_path = "$work\sample\claude.cmd"
       outside_minutes = 11 } | ConvertTo-Json | Set-Content "$work\config.json"
    Install 'first.log' @("/CONFIGFILE=$work\config.json")
    Assert ((Get-App).Count -eq 0) 'a silent installation does not start the program'
    Assert ((Get-SignIn) -like '*WoWRunReports.exe" tray') 'it starts at sign-in'
    Assert ((Get-Item "$app\WoWRunReports.exe").VersionInfo.ProductVersion -eq (& "$app\wrr.exe" --version)) 'the version is in the file'

    Write-Host "`n== Checks"
    $said = & "$app\wrr.exe" doctor
    $code = $LASTEXITCODE
    $said | Out-Host
    Assert ($code -eq 0) 'doctor finds no problems'
    Assert ($said -match 'Discord bot support works') 'the packages of the Discord bot are in the app'
    Assert ($said -match 'Claude API support works') 'the package of the Claude API is in the app'
    Assert ((Wrr check-rules) -eq 0) 'check-rules finds no problems'
    Assert ((Wrr settings --smoke) -eq 0) 'the settings window can be made'

    Write-Host "`n== A sample report through Edge"
    $log = (Get-Item "$work\sample\Logs\*.txt").FullName
    Assert ((Wrr run-now --no-post --log $log --out "$work\out") -eq 0) 'the report was made'
    $made = @(Get-Item "$work\out\*.pdf")
    Assert ($made.Count -eq 1 -and $made[0].Length -gt 20000) 'there is one PDF of a real size'
    New-Item -ItemType Directory (Split-Path $Pdf) -Force | Out-Null
    Copy-Item $made[0] $Pdf

    Write-Host "`n== The tray program"
    Start-Process "$programs\WoW run reports.lnk"
    Wait-Until { (Test-Path "$user\data\wrr.log") -and (Select-String -Path "$user\data\wrr.log" -SimpleMatch -Pattern 'watching for') } 'it watches'
    Start-Sleep 15
    Assert ((Get-App).Count -eq 1) 'it stays alive'
    Start-Process "$app\WoWRunReports.exe" -Wait
    Assert ((Get-App).Count -eq 1) 'a second start does not make a second copy'
    Assert (-not (Select-String -Path "$user\data\wrr.log" -Pattern ' (ERROR|WARNING) ')) 'nothing is wrong in its log'

    Write-Host "`n== An update over itself while it runs"
    $before = (Get-App)[0].Id
    $settings = (Get-FileHash "$user\config.json").Hash
    Set-Content "$user\rules\mine.txt" 'keep me'
    Install 'update.log' @('/RELAUNCH=1')
    Wait-Until { (Get-App).Count -eq 1 -and (Get-App)[0].Id -ne $before } 'the new one was started'
    Assert ((Get-FileHash "$user\config.json").Hash -eq $settings) 'the settings are the same'
    Assert (Test-Path "$user\rules\mine.txt") 'the own rules folder is the same'
    Wait-Until { @(Select-String -Path "$user\data\wrr.log" -SimpleMatch -Pattern 'watching for').Count -eq 2 } 'it watches again'
    Assert ((Wrr stop --wait 60) -eq 0) 'it can be stopped'
    Wait-Until { (Get-App).Count -eq 0 } 'it has ended' 10

    Write-Host "`n== Removing it while it runs"
    Start-Process "$app\WoWRunReports.exe"
    Wait-Until { @(Select-String -Path "$user\data\wrr.log" -SimpleMatch -Pattern 'watching for').Count -eq 3 } 'it runs'
    Uninstall
    Assert (-not (Select-String -Path "$user\data\wrr.log" -Pattern 'posted|queued')) 'nothing was posted'

    Write-Host "`n== Installing it again with the settings that were kept"
    Install 'again.log' @()
    Assert ((Get-SignIn) -like '*WoWRunReports.exe" tray') 'it starts at sign-in again'
    Assert ((Get-FileHash "$user\config.json").Hash -eq $settings) 'the settings are the same'
    Remove-ItemProperty $runKey WoWRunReports    # what the settings window does when it is switched off
    Install 'off.log' @()
    Assert (-not (Get-SignIn)) 'an update leaves it switched off'
    Uninstall
    Remove-Item $user -Recurse -Force

    Write-Host "`n== The program updates itself from an older version"
    $name = Split-Path $Setup -Leaf
    $version = $name -replace '^WoW-run-reports-setup-|\.exe$'
    $web = New-Item -ItemType Directory "$work\web\v$version" -Force
    @{ tag_name = "v$version"; assets = @(@{ name = $name }, @{ name = "$name.sha256" }) } | ConvertTo-Json |
        Set-Content "$work\web\latest.json"
    # First one that breaks off halfway: the end of the packed files is damaged, but the SHA-256 is right.
    $bytes = [IO.File]::ReadAllBytes($Setup)
    for ($i = [int]($bytes.Length * 0.8); $i -lt $bytes.Length * 0.8 + 1000; $i++) { $bytes[$i] = $bytes[$i] -bxor 255 }
    [IO.File]::WriteAllBytes("$web\$name", $bytes)
    "$((Get-FileHash "$web\$name").Hash)  $name" | Set-Content "$web\$name.sha256"
    $server = Start-Process python '-m', 'http.server', '8765', '--bind', '127.0.0.1', '--directory', "`"$work\web`"" -PassThru -WindowStyle Hidden
    Install 'older.log' @("/CONFIGFILE=$work\config.json") 0 $Older
    Assert ((& "$app\wrr.exe" --version) -eq '0.0.1') 'the older version is there'
    $settings = (Get-FileHash "$user\config.json").Hash
    Start-Process "$app\WoWRunReports.exe"
    Wait-Until { (Get-LogCount "the update to $version broke off") -eq 1 } 'an update that breaks off is told' 180
    Assert ((& "$app\wrr.exe" --version) -eq '0.0.1') 'the older version was put back'
    Assert (-not (Test-Path "$app\old")) 'nothing is left of the attempt'
    Assert ((Get-App).Count -eq 1) 'it runs again'
    Assert ((Wrr stop --wait 60) -eq 0) 'it can be stopped'
    Copy-Item $Setup, "$Setup.sha256" $web -Force
    Remove-Item "$user\data\update.json"    # so it looks again right away
    Start-Process "$app\WoWRunReports.exe"
    Wait-Until { (Get-LogCount "INFO version $version") -eq 1 } 'the new version was started' 180
    Wait-Until { (Get-App).Count -eq 1 } 'only the new one runs'
    Assert ((& "$app\wrr.exe" --version) -eq $version) 'it is the new version'
    Assert ((Get-LogCount 'broke off') -eq 1) 'this time it did not break off'
    Assert (-not (Test-Path "$app\old")) 'nothing is left of the older version'
    Assert ((Get-FileHash "$user\config.json").Hash -eq $settings) 'the settings are the same'
    Assert ((Get-SignIn) -like '*WoWRunReports.exe" tray') 'it still starts at sign-in'
    Uninstall
    Remove-Item $user -Recurse -Force

    Write-Host "`n== Taking over from a git clone"
    $clone = "$work\clone"
    New-Item -ItemType Directory "$clone\data\history" -Force | Out-Null
    Copy-Item "$source\wrr.py", "$source\wow_run_reports", "$source\rules" $clone -Recurse
    @{ log_dir = "$work\empty".Replace('\', '/'); discord_webhook_url = $webhook; outside_minutes = 9 } | ConvertTo-Json |
        Set-Content "$clone\config.json"
    '{"since": 5000000000.0, "queue": [], "reviewed": {"901-7": 2}}' | Set-Content "$clone\data\state.json"
    '{}' | Set-Content "$clone\data\history\901.json"
    $rule = Get-Content "$clone\rules\druid-bear.md" -Raw
    Set-Content "$clone\rules\druid-bear.md" ($rule -replace '(?m)^checked: .*?$', 'checked: 2030-01-01')
    $pythonw = Join-Path (Split-Path (python -c 'import sys; print(sys.executable)')) 'pythonw.exe'
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($startup)
    $link.TargetPath = $pythonw
    $link.Arguments = "`"$clone\wrr.py`" watch"
    $link.WorkingDirectory = $clone
    $link.Save()
    $button = "$clone\Review latest run.lnk"    # may be on a Stream Deck
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($button)
    $link.TargetPath = $pythonw
    $link.Arguments = "`"$clone\wrr.py`" run-now"
    $link.WorkingDirectory = $clone
    $link.Save()
    $old = Start-Process $pythonw "`"$clone\wrr.py`" watch" -WorkingDirectory $clone -PassThru
    Wait-Until { (Test-Path "$clone\data\wrr.log") -and (Select-String -Path "$clone\data\wrr.log" -SimpleMatch -Pattern 'watching for') } 'the old one runs'
    Install 'takeover.log' @()
    Wait-Until { $old.HasExited } 'the old one has stopped' 10
    Assert (-not (Test-Path $startup)) 'the old shortcut is gone'
    $config = Get-Content "$user\config.json" -Raw | ConvertFrom-Json
    Assert ($config.outside_minutes -eq 9 -and $config.discord_webhook_url -eq $webhook) 'the settings were taken over'
    $state = Get-Content "$user\data\state.json" -Raw | ConvertFrom-Json
    Assert ($state.since -eq 5000000000 -and $state.reviewed.'901-7' -eq 2) 'it knows what was posted before'
    Assert (Test-Path "$user\data\history\901.json") 'the history was taken over'
    Assert (((Get-ChildItem "$user\rules\*.md").Name -join ',') -eq 'druid-bear.md') 'only the changed rules were taken over'
    Assert (Test-Path "$clone\config.json") 'the clone is still there'
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($button)
    Assert ($link.TargetPath -eq "$app\WoWRunReports.exe" -and $link.Arguments -eq 'run-now') 'the old button opens the installed program'
    Start-Process $button
    Wait-Until { (Get-LogCount 'run-now: no dungeon run found') -eq 1 } 'and that looks for the latest run'
    Assert (-not (Select-String -Path "$clone\data\wrr.log" -SimpleMatch -Pattern 'run-now')) 'the old program does not'
    Uninstall
    Remove-Item $user -Recurse -Force
    Write-Host "`nEverything worked."
} catch {
    foreach ($file in "$user\data\wrr.log", (Get-ChildItem "$work\*.log" -ErrorAction SilentlyContinue)) {
        if (Test-Path $file) { Write-Host "--- $file"; Get-Content $file -Tail 40 | Out-Host }
    }
    throw
} finally {
    if ($server) { $server | Stop-Process -Force -ErrorAction SilentlyContinue }
    Get-App | Stop-Process -Force -ErrorAction SilentlyContinue
}
