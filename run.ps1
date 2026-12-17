param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PdfFiles
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:PYTHONPATH = if ($env:PYTHONPATH) { "$ScriptDir;$($env:PYTHONPATH)" } else { $ScriptDir }

$Py = Join-Path $ScriptDir ".venv-win\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    $Py = "python"
}
& $Py -m pdf_signer @PdfFiles
