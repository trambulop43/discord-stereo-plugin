<#
.SYNOPSIS
  EXAMPLE mass-deployment wrapper for StereoPatch (GPO startup/logon script, Intune Win32 app, SCCM).

.DESCRIPTION
  Copy this file, edit the values below and distribute it together with StereoPatch.exe
  (and StereoPatchGUI.exe, so the logon task runs without a console window).

  What it does, per machine/user:
    1. checks the executable against a SHA-256 you publish (optional but recommended),
    2. runs   StereoPatch.exe install --silent --key <TOKEN>
       which installs for the CURRENT USER only (no admin needed), validates the key first and
       refuses to install on an invalid key. Everything it changes is listed in packaging\README.md.
    3. returns the installer's exit code so the management tool can report success/failure.

  Exit codes: 0 ok | 1 failed | 3 invalid/expired license key | 6 installed, but the logon task
  could not be registered (use -NoTask to opt out of the task on purpose).

  Run it in the USER's context (per-user install). For Intune: "Install behavior = User".

  The key below is a placeholder. Never commit a real key; pass it from your deployment tool
  (Intune script parameter, GPO preference, secret store). Bulk keys are issued by the developers.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Key,                       # <TOKEN> from the developers
    [string]$Exe = (Join-Path $PSScriptRoot 'StereoPatch.exe'),
    [string]$ExpectedSha256,                                   # lower/upper case both fine
    [switch]$NoTask,                                           # install without the logon re-patch task
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $Exe)) { Write-Error "Not found: $Exe"; exit 1 }

if ($ExpectedSha256) {
    $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $Exe).Hash
    if ($actual -ne $ExpectedSha256) { Write-Error "SHA-256 mismatch for $Exe (got $actual)"; exit 1 }
}

if ($Uninstall) {
    # Restores the original Discord voice module first (needs no license), then removes everything.
    $p = Start-Process -FilePath $Exe -ArgumentList @('uninstall', '--silent') -Wait -PassThru -WindowStyle Hidden
    exit $p.ExitCode
}

$argList = @('install', '--silent', '--key', $Key)
if ($NoTask) { $argList += '--no-task' }

# Equivalent one-liner for a plain script:
#   StereoPatch.exe install --silent --key <TOKEN>
$p = Start-Process -FilePath $Exe -ArgumentList $argList -Wait -PassThru -WindowStyle Hidden
Write-Host "StereoPatch install exit code: $($p.ExitCode)"

# Intune detection rule (registry, per user):
#   HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\StereoPatch  (value DisplayName exists)
exit $p.ExitCode
