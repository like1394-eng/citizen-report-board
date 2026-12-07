param([switch]$DryRun)
$procs = Get-CimInstance Win32_Process
$wrap = @($procs | Where-Object { $_.Name -eq 'cmd.exe' -and $_.CommandLine -match 'run_server\.bat' })
$py = @($procs | Where-Object { $_.Name -match '^python' -and $_.CommandLine -match 'run\.py' })
Write-Host ("server windows: " + $wrap.Count + ", server programs: " + $py.Count)
if ($DryRun) { exit 0 }
foreach ($p in $wrap) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
foreach ($p in $py) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
