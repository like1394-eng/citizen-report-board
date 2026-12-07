# Loads API keys saved with setx (user environment variables) into this window, then starts the server.
# Old windows and tool shells do not know keys saved later, so start the server with this file.
#   powershell -ExecutionPolicy Bypass -File ops\start_server_with_keys.ps1
# (ASCII only on purpose: Windows PowerShell 5.1 misreads UTF-8 files without a BOM)
$names = "ANTHROPIC_API_KEY","KMA_API_KEY","KMA_HUB_KEY","SAFETYDATA_KEY","SAFETYDATA_TRAFFIC_KEY","SAFETYDATA_LANDSLIDE_KEY","NAVER_CLIENT_ID","NAVER_CLIENT_SECRET","ITS_API_KEY","VWORLD_KEY","REPORT_UPLOAD_KEY"
$loaded = @()
foreach ($n in $names) {
    $v = [Environment]::GetEnvironmentVariable($n, "User")
    if ($v) { Set-Item -Path ("Env:" + $n) -Value $v; $loaded += $n }
}
"keys loaded: " + ($loaded -join ", ")
$root = Split-Path -Parent $PSScriptRoot
Start-Process -FilePath (Join-Path $PSScriptRoot "start_all.bat") -WorkingDirectory $root
