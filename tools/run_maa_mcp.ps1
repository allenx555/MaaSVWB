$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$server = Join-Path $projectRoot ".ai-tools\maa-mcp\Scripts\maa-mcp.exe"

if (-not (Test-Path -LiteralPath $server)) {
    throw "MaaMCP is not installed. Run tools/setup_ai_dev.ps1 -WithMaaMcp first."
}

$savedOverride = $env:WIN_PD_OVERRIDE_LOCAL_APPDATA
try {
    $env:WIN_PD_OVERRIDE_LOCAL_APPDATA = Join-Path $projectRoot ".ai-tools\maa-mcp-data"
    & $server @args
    exit $LASTEXITCODE
} finally {
    $env:WIN_PD_OVERRIDE_LOCAL_APPDATA = $savedOverride
}
