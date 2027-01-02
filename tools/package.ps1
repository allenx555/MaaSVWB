param(
    [Parameter(Mandatory = $true)]
    [string]$Version,

    [Parameter(Mandatory = $true)]
    [ValidateSet("win-x64", "win-arm64")]
    [string]$RuntimeIdentifier,

    [string]$StagingRoot
)

$ErrorActionPreference = "Stop"

$projectRoot = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$outputRoot = $projectRoot
if ($StagingRoot) {
    # Compatibility checks own a new directory. Never clean a caller-supplied path.
    $outputRoot = [IO.Path]::GetFullPath($StagingRoot)
    if (Test-Path -LiteralPath $outputRoot) { throw "Staging directory already exists: $outputRoot" }
    [void][IO.Directory]::CreateDirectory($outputRoot)
}
$installPath = Join-Path $outputRoot "install"

$venvPython = Join-Path $projectRoot ".venv\Scripts\python.exe"
$python = if (Test-Path -LiteralPath $venvPython) { $venvPython } else { "python" }
$localDotnet = Join-Path $projectRoot ".dotnet\dotnet.exe"
$dotnet = if (Test-Path -LiteralPath $localDotnet) { $localDotnet } else { "dotnet" }
$projectFile = Join-Path $projectRoot "gui\MaaSVWB.Desktop\MaaSVWB.Desktop.csproj"

if (-not $StagingRoot -and (Test-Path -LiteralPath $installPath)) {
    if ([IO.Path]::GetDirectoryName($installPath) -ne $projectRoot) {
        throw "Refusing to clean an install directory outside the project root: $installPath"
    }
    Remove-Item -LiteralPath $installPath -Recurse -Force
}

Push-Location -LiteralPath $projectRoot
try {
    & $python tools/install.py $Version $outputRoot
    if ($LASTEXITCODE -ne 0) {
        throw "Resource installation failed with exit code $LASTEXITCODE."
    }

    & $python tools/build_runner.py $outputRoot
    if ($LASTEXITCODE -ne 0) {
        throw "Bundled runner build failed with exit code $LASTEXITCODE."
    }

    & $dotnet publish $projectFile `
        --configuration Release `
        --runtime $RuntimeIdentifier `
        --self-contained true `
        --output $installPath
    if ($LASTEXITCODE -ne 0) {
        throw "Desktop publish failed with exit code $LASTEXITCODE."
    }

    $dotnetCommand = Get-Command $dotnet -ErrorAction Stop
    $dotnetRoot = Split-Path -Parent $dotnetCommand.Source
    $licensesPath = Join-Path $installPath "licenses"
    foreach ($notice in @("LICENSE.txt", "ThirdPartyNotices.txt")) {
        $source = Join-Path $dotnetRoot $notice
        if (Test-Path -LiteralPath $source) {
            Copy-Item -LiteralPath $source -Destination (Join-Path $licensesPath "dotnet-$notice") -Force
        }
    }
}
finally {
    Pop-Location
}

Write-Host "Release package created in $installPath"
