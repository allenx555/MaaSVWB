param([switch]$WindowsHd, [switch]$Admin, [switch]$StartGame, [switch]$LauncherForeground)

$ErrorActionPreference = "Stop"
if (($Admin -or $StartGame -or $LauncherForeground) -and -not $WindowsHd) {
    throw "Use -WindowsHd for Windows HD options."
}
if ($LauncherForeground -and -not $StartGame) {
    throw "-LauncherForeground requires -StartGame."
}

$projectRoot = Split-Path -Parent $PSScriptRoot
$localDotnet = Join-Path $projectRoot ".dotnet\dotnet.exe"
$projectFile = Join-Path $projectRoot "gui\MaaSVWB.Desktop\MaaSVWB.Desktop.csproj"

if (-not (Test-Path -LiteralPath $localDotnet)) {
    throw "GUI environment is not ready. Run: powershell -ExecutionPolicy Bypass -File .\tools\setup_gui.ps1"
}

if ($WindowsHd) {
    # Leave the default desktop output untouched when another session has it open.
    $previousOutputPath = $env:BaseOutputPath
    try {
        $env:BaseOutputPath = Join-Path $projectRoot "artifacts\windows-hd\build\bin\"
        $hdArguments = @("--windows")
        if ($Admin) { $hdArguments += "--windows-admin" }
        if ($StartGame) { $hdArguments += "--start-game" }
        if ($LauncherForeground) { $hdArguments += "--launcher-foreground" }
        & $localDotnet run --project $projectFile -- @hdArguments
    } finally {
        $env:BaseOutputPath = $previousOutputPath
    }
} else {
    & $localDotnet run --project $projectFile
}
exit $LASTEXITCODE
