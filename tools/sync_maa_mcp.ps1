$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".ai-tools\maa-mcp\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "Run tools/setup_ai_dev.ps1 -WithMaaMcp first."
}
Push-Location -LiteralPath $root
try {
    & $python -X utf8 -m tools.maasvwb_mcp.sync
    if ($LASTEXITCODE -ne 0) { throw "Failed to stage MaaMCP resources." }
} finally {
    Pop-Location
}
