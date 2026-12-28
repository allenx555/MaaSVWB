# Offline by default. -Publish updates only the card-resources branch and a new cards-* tag.
param(
    [string]$ResourceDir = (Join-Path $PSScriptRoot "../artifacts/card-resources"),
    [switch]$Publish
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$directory = (Get-Item -LiteralPath $ResourceDir).FullName
$manifest = Get-Item -LiteralPath (Join-Path $directory "version.json")
$pack = Get-Item -LiteralPath (Join-Path $directory "cards.zip")
$python = Join-Path $root ".venv/Scripts/python.exe"
if (-not (Test-Path -LiteralPath $python)) { $python = "python" }
$raw = "https://raw.githubusercontent.com/allenx555/MaaSVWB/refs"
$branch = "refs/heads/card-resources"

function Invoke-CardResourceGit {
    & git -C $root @args
    if ($LASTEXITCODE -ne 0) { throw "Card resource git command failed (exit $LASTEXITCODE)." }
}

# Reuse the builder's validation of the embedded index, metadata and thumbnails.
# Keep the two verified inputs open for reading through the upload on Windows.
$check = @'
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from build_card_resources import manifest_for_pack

def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise SystemExit('Duplicate version.json field.')
    return fields

manifest, pack = map(Path, sys.argv[2:])
if not 0 < manifest.stat().st_size <= 4096:
    raise SystemExit('Invalid version.json length.')
expected = manifest_for_pack(pack)
actual = json.loads(manifest.read_text(encoding='utf-8'), object_pairs_hook=unique_fields)
if json.dumps(actual, sort_keys=True) != json.dumps(expected, sort_keys=True):
    raise SystemExit('version.json does not match the validated cards.zip. Rebuild both files.')
print(json.dumps(expected))
'@
$handles = @()
try {
    foreach ($file in @($manifest, $pack)) {
        $handles += [IO.File]::OpenRead($file.FullName)
    }
    $result = & $python -I -B -c $check $PSScriptRoot $manifest.FullName $pack.FullName
    if ($LASTEXITCODE -ne 0) { throw "Resource validation failed." }
    $metadata = $result | ConvertFrom-Json
    $version = [long]$metadata.version
    $tag = "cards-$version"
    if ($metadata.url -cne "$raw/tags/$tag/cards.zip") { throw "Unexpected package URL." }
    Write-Host "Resource version $version ($($metadata.image_count) images, $($metadata.bytes) bytes)"
    Write-Host "SHA-256 $($metadata.sha256)"
    Write-Host "Update manifest $raw/heads/card-resources/version.json"
    Write-Host "Package $($metadata.url)"
    if (-not $Publish) {
        Write-Host "Dry run complete. Use -Publish to check remote versions and publish."
        return
    }

    $remote = Invoke-CardResourceGit remote get-url --push origin
    if ($remote -notmatch '^(git@github\.com:|https://github\.com/)allenx555/MaaSVWB(\.git)?$') {
        throw "Expected origin to point to allenx555/MaaSVWB."
    }
    $parent = $null
    foreach ($line in (Invoke-CardResourceGit ls-remote --refs $remote $branch "refs/tags/cards-*")) {
        if ($line -match '^([a-f0-9]{40})\s+refs/heads/card-resources$') { $parent = $Matches[1] }
        if ($line -match 'refs/tags/cards-([0-9]+)$' -and [bigint]$Matches[1] -ge $version) {
            throw "Choose a version greater than $($Matches[1])."
        }
    }
    $parents = @()
    if ($parent) {
        Invoke-CardResourceGit fetch --no-tags --no-write-fetch-head $remote $branch
        $previous = (Invoke-CardResourceGit show "${parent}:version.json") -join "`n" | ConvertFrom-Json
        if (!$previous.version -or [long]$previous.version -ge $version) { throw "Unexpected previous resource version." }
        $parents = @("-p", $parent)
    }

    # A separate empty index keeps the resource history independent of main and
    # excludes all other local files, including raw art and current staged work.
    $originalIndex = $env:GIT_INDEX_FILE
    $temporary = Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName())
    try {
        $env:GIT_INDEX_FILE = $temporary
        Invoke-CardResourceGit read-tree --empty
        foreach ($file in @($manifest, $pack)) {
            $blob = Invoke-CardResourceGit hash-object -w --no-filters -- $file.FullName
            Invoke-CardResourceGit update-index --add --cacheinfo "100644,$blob,$($file.Name)"
        }
        $tree = Invoke-CardResourceGit write-tree
        $commit = Invoke-CardResourceGit commit-tree $tree @parents -m "chore: publish tracker resources $version"
    }
    finally {
        $env:GIT_INDEX_FILE = $originalIndex
        [IO.File]::Delete($temporary)
    }
    # A concurrent release fails atomically. Never force or move any existing tag.
    Invoke-CardResourceGit push --atomic $remote "${commit}:$branch" "${commit}:refs/tags/$tag"
    Write-Host "Published $tag at $commit"
}
finally {
    foreach ($handle in $handles) { $handle.Dispose() }
}
