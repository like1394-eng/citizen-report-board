param([string]$Name)
$cur = [Environment]::GetEnvironmentVariable($Name, 'User')
if ($cur) { $hint = "already saved - press Enter to keep it" } else { $hint = "not saved - press Enter to skip" }
$sec = Read-Host -AsSecureString ("  Paste the key for " + $Name + " (hidden, " + $hint + ")")
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try { $val = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
$val = $val.Trim()
if ($val -eq "") { Write-Host "  (unchanged)"; exit 0 }
[Environment]::SetEnvironmentVariable($Name, $val, 'User')
Write-Host "  saved."
