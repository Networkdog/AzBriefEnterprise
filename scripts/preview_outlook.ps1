<#
.SYNOPSIS
  Shows how classic Outlook lays out a mail: opens an HTML file with Word and exports it as PDF.

.DESCRIPTION
  Outlook on Windows uses the layout engine of Word, which ignores much of CSS that a browser knows.
  Nothing is sent, and a Word window that is already open is left alone. Needs Windows with Word.

.EXAMPLE
  python -m scripts.preview_email
  .\scripts\preview_outlook.ps1 out\email-preview\digest.html
#>
param(
    [string]$Source = 'out\email-preview\digest.html',
    [string]$Target = [IO.Path]::ChangeExtension($Source, '.outlook.pdf')
)
$ErrorActionPreference = 'Stop'

$html = (Resolve-Path $Source).Path
$pdf = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Target)
Remove-Item $pdf -ErrorAction SilentlyContinue   # an older result must not pass for the new one
$word = New-Object -ComObject Word.Application
try {
    $word.Visible = $false
    $word.DisplayAlerts = 0
    $document = $word.Documents.Open($html, $false, $true, $false)
    $page = $document.PageSetup
    foreach ($side in 'LeftMargin', 'RightMargin', 'TopMargin', 'BottomMargin') { $page.$side = 12 }
    $page.PageWidth = 600     # room for the 740 pixels that a mail takes in Outlook
    $page.PageHeight = 1584   # the longest page that Word knows
    $document.ExportAsFixedFormat($pdf, 17)
    $document.Close(0)
} finally {
    $word.Quit(0)
    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($word)
}
if (-not (Test-Path $pdf)) { throw 'Word did not write the PDF. Run the script again.' }
Write-Output $pdf
