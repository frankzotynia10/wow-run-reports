<#
Sets up the run review watcher for the current user. No admin rights needed.
  .\install.ps1              first setup, or run again after changing config.json
  .\install.ps1 -Uninstall   stop the watcher and remove the shortcuts
#>
param([switch]$Uninstall)
$ErrorActionPreference = 'Stop'

$root = $PSScriptRoot
$main = Join-Path $root 'wrr.py'
$startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'WoW run reports.lnk'
$button = Join-Path $root 'Review latest run.lnk'
$configFile = Join-Path $root 'config.json'

function Find-Python {
    foreach ($try in @(@('py', '-3'), @('python'))) {
        if (-not (Get-Command $try[0] -ErrorAction SilentlyContinue)) { continue }
        $rest = @($try | Select-Object -Skip 1)
        $code = 'import sys; print(sys.executable if sys.version_info >= (3, 11) else str())'
        try { $found = & $try[0] @rest -c $code 2>$null } catch { $found = $null }
        if ($found -and (Test-Path $found)) { return $found }
    }
    throw 'Python 3.11 or newer was not found. Install it from python.org, then run this again.'
}

function New-Shortcut($path, $arguments, $about) {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
    $link.TargetPath = $pythonw
    $link.Arguments = "`"$main`" $arguments"
    $link.WorkingDirectory = $root
    $link.Description = $about
    $link.Save()
}

# Ask a running watcher to stop, and wait until it has let go of its lock.
function Stop-Watcher {
    $lock = Join-Path $dataDir 'watcher.lock'
    if (-not (Test-Path $lock)) { return }
    & $python $main stop
    Write-Host 'Waiting for the watcher to stop. This can take a few minutes if it is making a review.'
    for ($i = 0; $i -lt 1200; $i++) {
        try {
            $stream = [IO.File]::Open($lock, 'Open', 'ReadWrite', 'ReadWrite')
            try { $stream.Lock(0, 1); $stream.Unlock(0, 1) } finally { $stream.Dispose() }
            return
        } catch { Start-Sleep -Seconds 1 }
    }
    throw 'The watcher did not stop. Sign out of Windows and back in, then run this again.'
}

$python = Find-Python
$pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
if (-not (Test-Path $pythonw)) { throw "pythonw.exe is missing next to $python" }

$dataDir = Join-Path $root 'data'
if (Test-Path $configFile) {
    $config = Get-Content $configFile -Raw | ConvertFrom-Json
    if ($config.data_dir) { $dataDir = $config.data_dir }
}

if ($Uninstall) {
    Stop-Watcher
    Remove-Item $startup, $button -ErrorAction SilentlyContinue
    Write-Host 'Removed. config.json and the data folder are still here; delete this folder to remove everything.'
    exit 0
}

if (-not (Test-Path $configFile)) {
    $config = Get-Content (Join-Path $root 'config.example.json') -Raw | ConvertFrom-Json
    $folder = Read-Host "Combat log folder (Enter for $($config.log_dir))"
    if ($folder) { $config.log_dir = $folder.Trim('"', ' ').Replace('\', '/') }
    $secret = Read-Host 'Discord webhook address (it stays hidden while you paste it)' -AsSecureString
    $config.discord_webhook_url = (New-Object Net.NetworkCredential('', $secret)).Password.Trim()
    $config | ConvertTo-Json | Set-Content $configFile -Encoding UTF8
    Write-Host "Saved $configFile"
}

Stop-Watcher
New-Shortcut $startup 'watch' 'Posts a review after each dungeon run'
New-Shortcut $button 'run-now' 'Reviews the latest dungeon run now'
& $python $main doctor
Start-Process $pythonw -ArgumentList "`"$main`" watch" -WorkingDirectory $root
Write-Host ''
Write-Host 'The watcher is running and starts by itself when you sign in.'
Write-Host "Button for a Stream Deck: $button"
