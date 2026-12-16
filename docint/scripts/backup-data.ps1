param(
    [Parameter(Mandatory = $false)]
    [string]$DestDir,
    [Parameter(Mandatory = $false)]
    [string]$RestoreZip,
    [Parameter(Mandatory = $false)]
    [string]$RestoreDb = "docint",
    [Parameter(Mandatory = $false)]
    [string]$RestoreObjectsDir = ""
)

$ErrorActionPreference = "Stop"
$DocintRoot = (Resolve-Path (Split-Path -Parent $PSScriptRoot)).Path
Add-Type -AssemblyName System.IO.Compression.FileSystem

if (-not [string]::IsNullOrWhiteSpace($RestoreZip)) {
    if (-not (Test-Path $RestoreZip)) {
        throw "Backup zip not found: $RestoreZip"
    }
    $TempExtract = Join-Path ([IO.Path]::GetTempPath()) ("docint-data-restore-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $TempExtract | Out-Null
    try {
        [System.IO.Compression.ZipFile]::ExtractToDirectory((Resolve-Path $RestoreZip).Path, $TempExtract)
        $SqlPath = Join-Path $TempExtract "postgres.sql"
        if (-not (Test-Path $SqlPath)) {
            throw "postgres.sql missing from backup zip"
        }
        Push-Location $DocintRoot
        try {
            if ($RestoreDb -ne "docint") {
                docker compose exec -T postgres psql -U postgres -d postgres -c "DROP DATABASE IF EXISTS $RestoreDb WITH (FORCE);" | Out-Null
                docker compose exec -T postgres psql -U postgres -d postgres -c "CREATE DATABASE $RestoreDb;" | Out-Null
            }
            Get-Content -Path $SqlPath -Raw | docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d $RestoreDb | Out-Null
            if ($LASTEXITCODE -ne 0) {
                throw "psql restore failed ($LASTEXITCODE)"
            }
        }
        finally {
            Pop-Location
        }
        $ObjectsSrc = Join-Path $TempExtract "objects"
        if ((Test-Path $ObjectsSrc) -and -not [string]::IsNullOrWhiteSpace($RestoreObjectsDir)) {
            New-Item -ItemType Directory -Force -Path $RestoreObjectsDir | Out-Null
            Copy-Item -Path (Join-Path $ObjectsSrc "*") -Destination $RestoreObjectsDir -Recurse -Force -ErrorAction SilentlyContinue
            $restoredFiles = @(Get-ChildItem -Path $RestoreObjectsDir -Recurse -File)
            Write-Host "Restored object-store files: $($restoredFiles.Count)"
            if ($restoredFiles.Count -gt 0) {
                $first = $restoredFiles[0]
                $hash = (Get-FileHash -Path $first.FullName -Algorithm SHA256).Hash.ToLower()
                Write-Host "Checked restored object '$($first.Name)' SHA-256: $hash"
            }
        }
        Write-Host "Restored Postgres DB '$RestoreDb' from $RestoreZip"
    }
    finally {
        if (Test-Path $TempExtract) {
            Remove-Item -Recurse -Force $TempExtract
        }
    }
    exit 0
}

if ([string]::IsNullOrWhiteSpace($DestDir)) {
    throw "Provide -DestDir for backup or -RestoreZip for restore."
}
if (-not (Test-Path $DestDir)) {
    New-Item -ItemType Directory -Force -Path $DestDir | Out-Null
}
$ResolvedDest = (Resolve-Path $DestDir).Path
$Stamp = Get-Date -Format "yyyy-MM-dd_HHmmss"
$ZipPath = Join-Path $ResolvedDest "docint-data-$Stamp.zip"
if (Test-Path $ZipPath) {
    throw "Refusing to overwrite existing data backup zip: $ZipPath"
}

$TempStage = Join-Path ([IO.Path]::GetTempPath()) ("docint-data-backup-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $TempStage | Out-Null

try {
    Push-Location $DocintRoot
    try {
        $SqlOut = Join-Path $TempStage "postgres.sql"
        docker compose exec -T postgres pg_dump -U postgres -d docint --no-owner --no-privileges | Set-Content -Path $SqlOut -Encoding UTF8
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $SqlOut)) {
            throw "pg_dump failed ($LASTEXITCODE)"
        }
    }
    finally {
        Pop-Location
    }

    $ObjectsStage = Join-Path $TempStage "objects"
    New-Item -ItemType Directory -Force -Path $ObjectsStage | Out-Null
    $LocalObjects = Join-Path $DocintRoot "backend\data\objects"
    if (Test-Path $LocalObjects) {
        Copy-Item -Path (Join-Path $LocalObjects "*") -Destination $ObjectsStage -Recurse -Force -ErrorAction SilentlyContinue
    }

    [System.IO.Compression.ZipFile]::CreateFromDirectory($TempStage, $ZipPath)
    $info = Get-Item $ZipPath
    $objCount = @(Get-ChildItem -Path $ObjectsStage -Recurse -File).Count
    Write-Host "Data backup created: $($info.FullName) ($($info.Length) bytes, $objCount object file(s))"
    Write-Host "WARNING: This dump contains plaintext invoice data. Store it encrypted (BitLocker or an AES-protected archive)."
}
finally {
    if (Test-Path $TempStage) {
        Remove-Item -Recurse -Force $TempStage
    }
}
