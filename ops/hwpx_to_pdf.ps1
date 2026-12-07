# Convert a .hwpx to PDF with Hancom Office (only when Hangul is installed on this PC).
# Used by app/reports.py for report PDFs. Usage: powershell -File hwpx_to_pdf.ps1 -File in.hwpx -Pdf out.pdf
# Hangul automation can hang if a previous hidden instance is still alive, so the caller kills leftover
# "-Automation" hwp.exe processes before and after each run (app/reports.py).
param([Parameter(Mandatory=$true)][string]$File,[Parameter(Mandatory=$true)][string]$Pdf)
$ErrorActionPreference = "Stop"
$File = (Resolve-Path -LiteralPath $File).Path
$Pdf = [IO.Path]::GetFullPath($Pdf)
$h = New-Object -ComObject HWPFrame.HwpObject
try {
  try { [void]$h.SetMessageBoxMode(0x00020021) } catch {}   # answer message boxes automatically (OK / Yes) instead of waiting
  try { [void]$h.RegisterModule("FilePathCheckDLL", "FilePathCheckerModule") } catch {}   # Hancom security module (no access prompt) if registered
  $h.XHwpWindows.Item(0).Visible = $false
  [void]$h.Open($File, "HWPX", "forceopen:true")
  [void]$h.SaveAs($Pdf, "PDF", "")
  "pages=$($h.PageCount)"
  try { [void]$h.Clear(1) } catch {}
} finally {
  $h.Quit()
  [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($h)
}
