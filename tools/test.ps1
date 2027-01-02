param([switch]$TagCI)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $projectRoot ".venv\Scripts\python.exe"
$python = if (Test-Path -LiteralPath $venvPython) { $venvPython } else { "python" }

Set-Location -LiteralPath $projectRoot
$env:PYTHONIOENCODING = "utf-8"

function Invoke-PythonStep {
    # Forward Python flags such as -I, -p and -v without PowerShell binding them.
    & $python @args
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

function Invoke-NodeStep {
    param([string]$Command)
    # Keep npm scripts and their children on the same Node as the version check.
    $originalPath = $env:Path
    $scripts = Split-Path -Parent $venvPython
    try {
        if (Test-Path -LiteralPath (Join-Path $scripts "node.exe")) {
            $env:Path = "$scripts;$originalPath"
        }
        # The npm 10 PowerShell shims reparse the call site and lose splatted arguments.
        if ($env:OS -eq "Windows_NT" -and $Command -in "npm", "npx") { $Command += ".cmd" }
        & $Command @args
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    finally {
        $env:Path = $originalPath
    }
}

if ($TagCI) {
    # Match the full workflow_call path of .github/workflows/check.yml.
    $dotnet = Join-Path $projectRoot ".dotnet\dotnet.exe"
    if (-not (Test-Path -LiteralPath $dotnet)) { $dotnet = "dotnet" }
    if ((Invoke-NodeStep node --version) -notmatch '^v22\.' -or (& $dotnet --version) -notmatch '^10\.0\.' -or
        -not (Test-Path -LiteralPath $venvPython) -or (& $venvPython --version) -notmatch '^Python 3\.12\.') {
        throw "Tag CI requires Node.js 22, .NET SDK 10.0 and Python 3.12 in .venv."
    }

    Write-Host "[test] Contribution checks and release scope"
    Invoke-PythonStep -m unittest discover -s .github/scripts -p 'test_*.py' -v
    $previousBase = $env:BASE_SHA
    $previousOutput = $env:GITHUB_OUTPUT
    $plan = New-TemporaryFile
    try {
        $env:BASE_SHA = $null
        $env:GITHUB_OUTPUT = $plan.FullName
        Invoke-PythonStep -I .github/scripts/ci_scope.py
        $checks = Get-Content -LiteralPath $plan.FullName
        foreach ($name in "resource", "desktop", "maa") {
            if ($checks -notcontains "$name=true") { throw "Tag CI requires the $name check." }
        }
    }
    finally {
        $env:BASE_SHA = $previousBase
        $env:GITHUB_OUTPUT = $previousOutput
        Remove-Item -LiteralPath $plan.FullName
    }

    Write-Host "[test] Node dependencies and Maa checks"
    Invoke-NodeStep npm ci
    Invoke-NodeStep npx @nekosu/maa-tools check
    & (Join-Path $PSScriptRoot "setup_dev.ps1") -SkipTests
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "[test] Unit tests"
$previousOcr = $env:MAASVWB_REQUIRE_OCR
try {
    if ($TagCI) { $env:MAASVWB_REQUIRE_OCR = "1" }
    Invoke-PythonStep -m unittest discover -s tests -v
}
finally {
    $env:MAASVWB_REQUIRE_OCR = $previousOcr
}

Write-Host "[test] Catalog and solution validation"
Invoke-PythonStep tools/validate_content.py

Write-Host "[test] AI development tool pins"
Invoke-PythonStep tools/validate_ai_tools.py

Write-Host "[test] Version pins and generated Project Interface"
Invoke-PythonStep tools/validate_versions.py
Invoke-PythonStep tools/generate_interface.py --check

Write-Host "[test] Python compile check"
Invoke-PythonStep -m compileall -q agent tools tests

Write-Host "[test] Python static type check"
if ($TagCI) { Invoke-NodeStep npx pyright --pythonpath .venv/Scripts/python.exe }
else { Invoke-NodeStep npm run typecheck }

Write-Host "[test] MaaFramework schema validation"
Invoke-PythonStep tools/validate_schema.py `
    --schema-dir deps/tools `
    --resource-dirs assets/resource --i18n-dir assets/i18n `
    --exclude-dirs assets/resource/solutions assets/resource/layouts `
    --interface-files assets/interface.json

if ($TagCI) {
    Write-Host "[test] Desktop build"
    & $dotnet build gui/MaaSVWB.Desktop/MaaSVWB.Desktop.csproj
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "[test] Desktop to Python process integration"
& (Join-Path $PSScriptRoot "test_gui.ps1")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($TagCI) {
    Write-Host "[test] Build host ZIP and verify in-place updates from v0.28.0 and the previous stable tag"
    Invoke-PythonStep -m pip install -r requirements-build.txt
    Invoke-PythonStep tools/check_update_compatibility.py --local
}

Write-Host "[test] All checks passed"
