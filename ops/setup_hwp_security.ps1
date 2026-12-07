# Register the Hancom automation security module so Hangul opens report files WITHOUT the "allow access" prompt.
# 1) Download the security module (FilePathCheckerModule) from the Hancom developer site and unzip it (Downloads is fine).
# 2) Run ops\setup_hwp_security.bat. This script:
#    - finds *FilePathChecker*.dll (in -Dll path, or under Downloads / Desktop),
#    - copies it to %LOCALAPPDATA%\jebotalk\ (stable place),
#    - writes HKCU\Software\HNC\HwpAutomation\Modules  FilePathCheckerModule = <dll path>  (no quotes),
#    - tests: Hangul RegisterModule must return True.
# (ASCII only on purpose: Windows PowerShell 5.1 misreads UTF-8 files without a BOM)
param([string]$Dll = "")
$ErrorActionPreference = "Stop"

if (-not $Dll) {
  $roots = @((Join-Path $env:USERPROFILE "Downloads"), (Join-Path $env:USERPROFILE "Desktop"))
  $found = @()
  foreach ($r in $roots) { if (Test-Path $r) { $found += Get-ChildItem -Path $r -Recurse -Filter "*FilePathChecker*.dll" -ErrorAction SilentlyContinue } }
  if (-not $found) { Write-Host "No *FilePathChecker*.dll found in Downloads/Desktop. Download and unzip the Hancom security module first."; exit 1 }
  # Hancom Office is 32-bit on most PCs (Program Files (x86)) -> prefer a 32-bit/x86 build if the zip has both
  $pick = $found | Where-Object { $_.FullName -match "x86|32" } | Select-Object -First 1
  if (-not $pick) { $pick = $found | Select-Object -First 1 }
  $Dll = $pick.FullName
}
if (-not (Test-Path -LiteralPath $Dll)) { Write-Host "DLL not found: $Dll"; exit 1 }

$dest = Join-Path $env:LOCALAPPDATA "jebotalk"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
$target = Join-Path $dest "FilePathCheckerModule.dll"
Copy-Item -LiteralPath $Dll -Destination $target -Force
Write-Host "copied: $Dll"
Write-Host "    -> $target"

$key = "HKCU:\Software\HNC\HwpAutomation\Modules"
New-Item -Path $key -Force | Out-Null
Set-ItemProperty -Path $key -Name "FilePathCheckerModule" -Value $target
Write-Host "registry: $key  FilePathCheckerModule = $target"

$h = New-Object -ComObject HWPFrame.HwpObject
try {
  $ok = $h.RegisterModule("FilePathCheckDLL", "FilePathCheckerModule")
  if ($ok) { Write-Host "TEST OK: Hangul accepted the security module. Reports will open without the access prompt." }
  else { Write-Host "TEST FAILED: RegisterModule returned False. The module may not match this Hangul version (32/64-bit or version)." }
} finally {
  $h.Quit()
  [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($h)
}
