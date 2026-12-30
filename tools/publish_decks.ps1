# Validate locally by default. Only -Publish writes to the independent deck-resources branch.
param(
    [string]$Catalog = (Join-Path $PSScriptRoot "../assets/decks/library.json"),
    [string]$Previous,
    [string]$DotNet,
    [switch]$Publish
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$file = Get-Item -LiteralPath $Catalog
$project = Join-Path $root "gui/MaaSVWB.Desktop.IntegrationTests/MaaSVWB.Desktop.IntegrationTests.csproj"
if (-not $DotNet) {
    $DotNet = Join-Path $root ".dotnet/dotnet.exe"
    if (-not (Test-Path -LiteralPath $DotNet)) { $DotNet = "dotnet" }
}

function Invoke-DeckGit {
    & git -C $root @args
    if ($LASTEXITCODE -ne 0) { throw "Deck resource git command failed (exit $LASTEXITCODE)." }
}

# Keep the validated bytes stable until Git has stored the snapshot.
$handle = [IO.File]::OpenRead($file.FullName)
try {
    if ($handle.Length -gt 2MB) { throw "Deck library exceeds 2 MiB." }
    $baseline = @()
    if ($Previous) { $baseline = @((Get-Item -LiteralPath $Previous).FullName) }
    # Always compare with the offline library, even before deck-resources exists.
    # An explicit -Previous is an additional, strictly older snapshot.
    & $DotNet run --project $project -- --validate-decks $root $file.FullName @baseline
    if ($LASTEXITCODE -ne 0) { throw "Invalid deck library." }
    if (-not $Publish) {
        Write-Host "Validation complete. No remote changes."
        return
    }

    $remote = Invoke-DeckGit remote get-url --push origin
    if ($remote -notmatch '^(git@github\.com:|https://github\.com/)allenx555/MaaSVWB(\.git)?$') {
        throw "Expected origin to point to allenx555/MaaSVWB."
    }

    $version = [long]((Get-Content -LiteralPath $file.FullName -Encoding UTF8 -Raw | ConvertFrom-Json).version)
    $branch = "refs/heads/deck-resources"
    $parent = $null
    foreach ($line in (Invoke-DeckGit ls-remote --refs $remote $branch "refs/tags/decks-*")) {
        if ($line -match '^([a-f0-9]{40})\s+refs/heads/deck-resources$') { $parent = $Matches[1] }
        if ($line -match 'refs/tags/decks-([0-9]+)$' -and [bigint]$Matches[1] -ge $version) {
            throw "Choose a version greater than $($Matches[1])."
        }
    }

    $parents = @()
    $temp = Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName())
    $oldIndex = $env:GIT_INDEX_FILE
    try {
        $previousTree = $parent
        if ($parent) {
            Invoke-DeckGit fetch --no-tags --no-write-fetch-head $remote $branch
            $parents = @("-p", $parent)
        }
        elseif (Invoke-DeckGit diff --name-only HEAD -- assets/decks/library.json) {
            # An in-place edit has changed the candidate and the baseline together. Check the committed
            # offline baseline as well, without parenting the resource branch to the app history.
            $previousTree = "HEAD:assets/decks"
        }
        if ($previousTree) {
            # Read a single fixed path from the previous public snapshot, preserving UTF-8.
            Invoke-DeckGit archive --format=zip "--output=$temp.zip" $previousTree library.json
            Add-Type -AssemblyName System.IO.Compression.FileSystem
            $archive = [IO.Compression.ZipFile]::OpenRead("$temp.zip")
            try {
                $entry = $archive.GetEntry("library.json")
                if (!$entry -or $entry.Length -gt 2MB) { throw "Unexpected previous snapshot." }
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, "$temp.json")
            }
            finally { $archive.Dispose() }
            & $DotNet run --no-build --project $project -- --validate-decks $root $file.FullName "$temp.json"
            if ($LASTEXITCODE -ne 0) { throw "Rejected deck version or revision change." }
        }

        # Use a fresh index. Never stage application changes, user decks or local files.
        $env:GIT_INDEX_FILE = $temp
        Invoke-DeckGit read-tree --empty
        $blob = Invoke-DeckGit hash-object -w --no-filters -- $file.FullName
        Invoke-DeckGit update-index --add --cacheinfo "100644,$blob,library.json"
        $tree = Invoke-DeckGit write-tree
        $commit = Invoke-DeckGit commit-tree $tree @parents -m "chore: publish deck library $version"
    }
    finally {
        $env:GIT_INDEX_FILE = $oldIndex
        [IO.File]::Delete($temp)
        [IO.File]::Delete("$temp.zip")
        [IO.File]::Delete("$temp.json")
    }

    Invoke-DeckGit push --atomic $remote "${commit}:$branch" "${commit}:refs/tags/decks-$version"
    Write-Host "Published deck library $version at $commit"
}
finally { $handle.Dispose() }
