param(
  [string]$Installer = ""
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
if (-not $Installer) {
  $Version = uv run python -c "import qtracker; print(qtracker.__version__)"
  if ($LASTEXITCODE -ne 0) { throw "Failed to determine QTracker version" }
  $Installer = "dist\windows\QTracker-Setup-$Version.exe"
}
if (-not (Test-Path $Installer)) { throw "Installer not found: $Installer" }
$InstallDir = Join-Path $env:TEMP ("qtr_verify_" + [guid]::NewGuid().ToString("N"))
try {
  Write-Host "Silent install to $InstallDir ..."
  $installArgs = @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=`"$InstallDir`"")
  $p = Start-Process -FilePath $Installer -ArgumentList $installArgs -Wait -PassThru
  if ($p.ExitCode -ne 0) { throw "Installer exited with $($p.ExitCode)" }
  $Exe = Join-Path $InstallDir "QTracker.exe"
  if (-not (Test-Path $Exe)) { throw "QTracker.exe missing after install" }
  uv run python scripts/verify_bundle.py "$InstallDir" --exe "$Exe"
  if ($LASTEXITCODE -ne 0) { throw "Bundle verification failed (exit $LASTEXITCODE)" }
  $server = (Get-ItemProperty "HKCU:\Software\Classes\.qtrk" -ErrorAction SilentlyContinue).'(default)'
  if ($server -ne "QTracker.Project") { throw ".qtrk registry association not found (value=$server)" }
  $uninstaller = Get-ChildItem $InstallDir -Filter "unins*.exe" | Select-Object -First 1
  if (-not $uninstaller) { throw "Uninstaller not found in $InstallDir" }
  $u = Start-Process -FilePath $uninstaller.FullName -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait -PassThru
  if ($u.ExitCode -ne 0) { throw "Uninstaller exited with $($u.ExitCode)" }
  Start-Sleep -Seconds 2
  if (Test-Path $Exe) { throw "Uninstall did not remove executable" }
  Write-Host "Windows installer verification complete (user data preserved)."
} finally {
  if (Test-Path $InstallDir) {
    $uninstaller = Get-ChildItem $InstallDir -Filter "unins*.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($uninstaller) {
      Start-Process -FilePath $uninstaller.FullName -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait -ErrorAction SilentlyContinue | Out-Null
      Start-Sleep -Seconds 2
    }
    if (Test-Path $InstallDir) {
      Remove-Item -Path $InstallDir -Recurse -Force -ErrorAction SilentlyContinue
    }
  }
}
