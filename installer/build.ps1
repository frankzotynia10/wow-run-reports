# Builds dist\WoW-run-reports-setup-<version>.exe and its .sha256 file. Needs Python, Inno Setup 6 and:
#   python -m pip install -r installer/requirements.txt
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)

$version = python -c 'import wow_run_reports; print(wow_run_reports.__version__)'
if ($LASTEXITCODE) { throw 'Python could not read the version' }
python -m PyInstaller installer/app.spec --noconfirm --clean --distpath build/app --workpath build/work
if ($LASTEXITCODE) { throw 'PyInstaller failed' }

$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw 'Inno Setup 6 was not found' }
& $iscc /Qp "/DAppVersion=$version" installer/setup.iss
if ($LASTEXITCODE) { throw 'Inno Setup failed' }

$setup = "WoW-run-reports-setup-$version.exe"
$hash = (Get-FileHash "dist/$setup" -Algorithm SHA256).Hash.ToLower()
[IO.File]::WriteAllText("$PWD/dist/$setup.sha256", "$hash  $setup`n")
Write-Host "dist/$setup $hash"
