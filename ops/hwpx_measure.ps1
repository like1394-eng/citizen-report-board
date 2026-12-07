# Open a .hwpx in Hancom Office (hidden) and report how Hangul laid it out, as JSON:
#   pages       : page count
#   page_starts : for each page, the body paragraph (and character position) at the top of the page
#   lines       : for the requested paragraphs, the character positions where each line starts, and the paragraph length
#   cells       : (-Cells) every table cell in document order: list id, text length and number of lines
# Used by app/report_fit.py to fix page-bottom gaps, split groups and short wrapped lines. Optionally also saves a PDF.
#   powershell -File hwpx_measure.ps1 -File in.hwpx -Json out.json [-Paras "3,5,7"] [-Cells] [-Pdf out.pdf]
# (ASCII only on purpose: Windows PowerShell 5.1 misreads UTF-8 files without a BOM)
param([Parameter(Mandatory=$true)][string]$File,[Parameter(Mandatory=$true)][string]$Json,[string]$Paras = "",[switch]$Cells,[string]$Pdf = "")
$ErrorActionPreference = "Stop"
$File = (Resolve-Path -LiteralPath $File).Path
$h = New-Object -ComObject HWPFrame.HwpObject
try {
  try { [void]$h.SetMessageBoxMode(0x00020021) } catch {}
  try { [void]$h.RegisterModule("FilePathCheckDLL", "FilePathCheckerModule") } catch {}   # Hancom security module (no access prompt) if registered
  $h.XHwpWindows.Item(0).Visible = $false
  [void]$h.Open($File, "HWPX", "forceopen:true")
  $n = $h.PageCount
  $starts = @()
  for ($pg = 1; $pg -le $n; $pg++) {
    $ps = $h.HParameterSet.HGotoE
    [void]$h.HAction.GetDefault("Goto", $ps.HSet)
    [void]$ps.HSet.SetItem("DialogResult", $pg)
    $ps.SetSelectionIndex = 1
    [void]$h.HAction.Execute("Goto", $ps.HSet)
    $s = $h.GetPosBySet()
    $starts += ,@([int]$s.Item("List"), [int]$s.Item("Para"), [int]$s.Item("Pos"))
  }
  $lines = @{}
  if ($Paras) {
    foreach ($tok in $Paras.Split(",")) {
      $p = [int]$tok
      if (-not $h.SetPos(0, $p, 0)) { continue }
      [void]$h.Run("MoveParaEnd")
      $len = [int]$h.GetPosBySet().Item("Pos")
      [void]$h.SetPos(0, $p, 0)
      $ls = @(0)
      for ($i = 0; $i -lt 12; $i++) {
        [void]$h.Run("MoveLineDown")
        $s = $h.GetPosBySet()
        if ([int]$s.Item("List") -ne 0 -or [int]$s.Item("Para") -ne $p) { break }
        $q = [int]$s.Item("Pos")
        if ($q -le $ls[-1]) { break }
        $ls += $q
      }
      $lines["$p"] = @{ "len" = $len; "starts" = $ls }
    }
  }
  $cellList = @()
  if ($Cells) {
    $miss = 0
    for ($l = 1; $l -lt 500 -and $miss -lt 15; $l++) {
      if (-not $h.SetPos($l, 0, 0)) { $miss++; continue }
      if ([int]$h.GetPosBySet().Item("List") -ne $l) { $miss++; continue }
      $miss = 0
      [void]$h.Run("MoveParaEnd")
      $len = [int]$h.GetPosBySet().Item("Pos")
      [void]$h.SetPos($l, 0, 0)
      $cn = 1
      $prev = 0
      for ($i = 0; $i -lt 6; $i++) {
        [void]$h.Run("MoveLineDown")
        $s = $h.GetPosBySet()
        if ([int]$s.Item("List") -ne $l -or [int]$s.Item("Para") -ne 0) { break }
        $q = [int]$s.Item("Pos")
        if ($q -le $prev) { break }
        $cn++
        $prev = $q
      }
      $cellList += ,@{ "list" = $l; "len" = $len; "n" = $cn }
    }
  }
  if ($Pdf) { [void]$h.SaveAs([IO.Path]::GetFullPath($Pdf), "PDF", "") }
  $out = @{ "pages" = $n; "page_starts" = $starts; "lines" = $lines; "cells" = $cellList }
  ($out | ConvertTo-Json -Depth 6 -Compress) | Out-File -FilePath $Json -Encoding utf8
  try { [void]$h.Clear(1) } catch {}
} finally {
  $h.Quit()
  [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($h)
}
