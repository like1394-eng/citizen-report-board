param([string]$Dest = "")
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if ($Dest -eq "") { $Dest = [Environment]::GetFolderPath('Desktop') }
$items = @(
  @{ Name = [regex]::Unescape('\uC81C\uBCF4\uD1A1 \uC11C\uBC84 \uCF1C\uAE30'); Target = "ops\run_server.bat" },
  @{ Name = [regex]::Unescape('\uC81C\uBCF4\uD1A1 \uC0C1\uD669\uD310 \uC5F4\uAE30'); Target = "ops\open_dashboard.bat" },
  @{ Name = [regex]::Unescape('\uC81C\uBCF4\uD1A1 \uC11C\uBC84 \uB044\uAE30'); Target = "ops\stop_server.bat" }
)
$sh = New-Object -ComObject WScript.Shell
foreach ($it in $items) {
  $lnk = $sh.CreateShortcut((Join-Path $Dest ($it.Name + ".lnk")))
  $lnk.TargetPath = Join-Path $root $it.Target
  $lnk.WorkingDirectory = $root
  $lnk.Save()
  Write-Host ("created: " + $it.Name)
}
