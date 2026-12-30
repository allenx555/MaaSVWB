# Turn one reviewed desktop submission into a new, independently validated library.
# The input library and any existing output are left untouched. No Git operations.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Draft,
    [string]$Catalog = (Join-Path $PSScriptRoot "../assets/decks/library.json"),
    [string]$Output = (Join-Path $PSScriptRoot "../artifacts/deck-resources/library.json"),
    [ValidatePattern('^SV-[0-9]{4,8}$')][string]$Id,
    [string[]]$Collections = @(),
    [string]$Changes = "",
    [switch]$Featured,
    [switch]$AsMaintainer,
    [string]$DotNet
)

$ErrorActionPreference = "Stop"
$source = Get-Item -LiteralPath $Catalog
$submission = Get-Item -LiteralPath $Draft
if ($source.Length -gt 2MB -or $submission.Length -gt 64KB) { throw "Input too large." }
$target = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
if (Test-Path -LiteralPath $target) { throw "Choose a new -Output file. Already exists: $target" }

$library = Get-Content -LiteralPath $source.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
$fields = Get-Content -LiteralPath $submission.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
if ($fields -isnot [pscustomobject]) { throw "Expected a single submission object." }
$allowed = @("name", "code", "author", "region", "purpose", "style", "game", "summary", "opening", "guide", "credit")
foreach ($key in $fields.PSObject.Properties.Name) {
    if ($key -cne "community" -and $allowed -cnotcontains $key) { throw "Unexpected submission property: $key" }
}

$revision = 1
if ($Id) {
    $history = @($library.decks | Where-Object { $_.id -ceq $Id })
    if ($history.Count -gt 0) {
        $revision = 1 + [int](($history | Measure-Object -Property revision -Maximum).Maximum)
        if (-not $Changes.Trim()) { throw "Supply -Changes for a new revision of $Id." }
    }
}
else {
    $highest = ($library.decks | ForEach-Object { [int]$_.id.Substring(3) } | Measure-Object -Maximum).Maximum
    $Id = "SV-{0:D4}" -f (1 + [int]$highest)
}
$now = Get-Date
$entry = [ordered]@{ id = $Id; revision = $revision; updated = $now.ToString("yyyy-MM-dd") }
foreach ($key in $allowed) {
    if ($fields.PSObject.Properties[$key]) { $entry[$key] = $fields.$key }
}
$entry["community"] = -not $AsMaintainer
$entry["featured"] = [bool]$Featured
$entry["changes"] = $Changes
$library.decks += [pscustomobject]$entry
foreach ($group in $Collections) {
    $match = $library.collections | Where-Object { $_.id -ceq $group }
    if (-not $match) { throw "Unknown collection: $group" }
    if ($match.decks -cnotcontains $Id) { $match.decks += $Id }
}
$library.version = [Math]::Max([long]$library.version + 1, [long]$now.ToString("yyyyMMdd01"))
$null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))
$temp = $target + "." + [Guid]::NewGuid().ToString("N") + ".tmp"
try {
    $json = $library | ConvertTo-Json -Depth 12
    [IO.File]::WriteAllText($temp, $json + [Environment]::NewLine, [Text.UTF8Encoding]::new($false))
    & (Join-Path $PSScriptRoot "publish_decks.ps1") -DotNet $DotNet -Catalog $temp -Previous $source.FullName
    [IO.File]::Move($temp, $target)
    Write-Host "Prepared $Id@$revision at $target"
}
finally { [IO.File]::Delete($temp) }
