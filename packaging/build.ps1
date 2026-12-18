<#
.SYNOPSIS
  Build StereoPatch.exe (console) and StereoPatchGUI.exe (windowed) with PyInstaller.

.DESCRIPTION
  Output goes to <repo>\dist (gitignored): the two executables plus SHA256SUMS.txt.
  Python is chosen in this order: -Python, env STEREOPATCH_PYTHON, <repo>\.venv, then `python` on PATH.
  The interpreter must have the project dependencies and PyInstaller installed
  (pip install -e .[dev]).

.EXAMPLE
  .\packaging\build.ps1 -Python E:\discord_stereo_patcher\.venv\Scripts\python.exe
#>
[CmdletBinding()]
param(
    [string]$Python,
    [switch]$KeepBuildDir
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not $Python) { $Python = $env:STEREOPATCH_PYTHON }
if (-not $Python -and (Test-Path "$Root\.venv\Scripts\python.exe")) { $Python = "$Root\.venv\Scripts\python.exe" }
if (-not $Python) { $Python = 'python' }
Write-Host "Python: $Python"

& $Python -c "import PyInstaller, customtkinter, cryptography; print('PyInstaller', PyInstaller.__version__)"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller/customtkinter/cryptography missing for $Python" }

$Dist  = Join-Path $Root 'dist'
$Work  = Join-Path $Root 'build'
if (-not $KeepBuildDir -and (Test-Path $Work)) { Remove-Item -Recurse -Force $Work }
if (Test-Path $Dist) { Remove-Item -Recurse -Force $Dist }

& $Python -m PyInstaller --noconfirm --clean --distpath $Dist --workpath $Work "$Root\packaging\stereopatch.spec"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }

$exes = Get-ChildItem $Dist -Filter *.exe | Sort-Object Name
if (-not $exes) { throw 'No executables were produced.' }

$lines = foreach ($exe in $exes) {
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $exe.FullName).Hash.ToLower()
    "{0} *{1}" -f $hash, $exe.Name
}
$lines | Set-Content -Encoding ascii (Join-Path $Dist 'SHA256SUMS.txt')

Write-Host ''
Write-Host 'Built:'
foreach ($exe in $exes) { Write-Host ("  {0}  {1:N1} MB" -f $exe.FullName, ($exe.Length / 1MB)) }
Write-Host ''
Write-Host 'SHA-256 (also in dist\SHA256SUMS.txt):'
$lines | ForEach-Object { Write-Host "  $_" }
Write-Host ''
Write-Host 'Smoke test: dist\StereoPatch.exe --help'
