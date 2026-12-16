param(
    [Parameter(Mandatory = $true)]
    [string]$DestDir
)

$ErrorActionPreference = "Stop"

$DocintRoot = (Resolve-Path (Split-Path -Parent $PSScriptRoot)).Path
if (-not (Test-Path $DestDir)) {
    New-Item -ItemType Directory -Force -Path $DestDir | Out-Null
}
$ResolvedDest = (Resolve-Path $DestDir).Path

$DateStamp = Get-Date -Format "yyyy-MM-dd"
$ZipName = "docint-$DateStamp.zip"
$ZipPath = Join-Path $ResolvedDest $ZipName

if (Test-Path $ZipPath) {
    throw "Refusing to overwrite existing backup zip: $ZipPath"
}

$ExcludedDirNames = @(
    "node_modules",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "pgdata",
    "seaweeddata"
)
$ExcludedRelPaths = @(
    "data\inbox",
    "data\objects",
    "backend\data\objects",
    "backend\evals\private"
)

function Test-Excluded {
    param([string]$RelPath, [bool]$IsDir)
    $norm = $RelPath.TrimStart("\")
    $parts = $norm.Split("\")
    foreach ($p in $parts) {
        if ($ExcludedDirNames -contains $p) { return $true }
    }
    foreach ($prefix in $ExcludedRelPaths) {
        if ($norm -eq $prefix -or $norm.StartsWith("$prefix\")) { return $true }
    }
    if (-not $IsDir) {
        $leaf = $parts[-1]
        if ($leaf -eq ".env" -or ($leaf.StartsWith(".env.") -and -not $leaf.EndsWith(".example"))) {
            return $true
        }
    }
    return $false
}

$TempStage = Join-Path ([IO.Path]::GetTempPath()) ("docint-backup-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $TempStage | Out-Null

try {
    $allItems = Get-ChildItem -Path $DocintRoot -Recurse -Force
    foreach ($item in $allItems) {
        $rel = $item.FullName.Substring($DocintRoot.Length).TrimStart("\")
        if ([string]::IsNullOrEmpty($rel)) { continue }
        if (Test-Excluded -RelPath $rel -IsDir $item.PSIsContainer) { continue }
        $target = Join-Path $TempStage $rel
        if ($item.PSIsContainer) {
            New-Item -ItemType Directory -Force -Path $target | Out-Null
        }
        else {
            $parent = Split-Path -Parent $target
            if (-not (Test-Path $parent)) {
                New-Item -ItemType Directory -Force -Path $parent | Out-Null
            }
            Copy-Item -Path $item.FullName -Destination $target -Force
        }
    }

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory($TempStage, $ZipPath)

    $zipInfo = Get-Item $ZipPath
    $sizeMb = [math]::Round($zipInfo.Length / 1MB, 2)
    Write-Host "Backup created: $($zipInfo.FullName)"
    Write-Host "Zip size      : $($zipInfo.Length) bytes ($sizeMb MB)"
    Write-Host "Top-level entries:"

    $zip = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        $top = $zip.Entries | ForEach-Object { ($_.FullName -split "[/\\]")[0] } | Sort-Object -Unique
        foreach ($entry in $top) {
            Write-Host "  - $entry"
        }
    }
    finally {
        $zip.Dispose()
    }
}
finally {
    if (Test-Path $TempStage) {
        Remove-Item -Path $TempStage -Recurse -Force -ErrorAction SilentlyContinue
    }
}
