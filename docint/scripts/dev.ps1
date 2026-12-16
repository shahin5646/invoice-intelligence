$ErrorActionPreference = "Stop"

$DocintRoot = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $DocintRoot "backend"
$Frontend = Join-Path $DocintRoot "frontend"
$EnvFile = Join-Path $Backend ".env"
$ComposeEnvFile = Join-Path $DocintRoot ".env"

if (-not (Test-Path $EnvFile)) {
    throw "Missing $EnvFile. Copy backend/.env.example to backend/.env first."
}
if (-not (Test-Path $ComposeEnvFile)) {
    throw "Missing $ComposeEnvFile. Copy docint/.env.example to docint/.env first."
}

$authPassword = $null
foreach ($line in Get-Content $EnvFile) {
    $trimmed = $line.Trim()
    if ($trimmed -eq "" -or $trimmed.StartsWith("#")) { continue }
    if ($trimmed -match "^AUTH_PASSWORD\s*=\s*(.*)$") {
        $authPassword = $matches[1].Trim().Trim('"').Trim("'")
        break
    }
}

if ([string]::IsNullOrWhiteSpace($authPassword) -or $authPassword -eq "change-me-in-local-dev") {
    Write-Error "Refusing to start: set a non-default AUTH_PASSWORD in $EnvFile (currently empty or 'change-me-in-local-dev')."
    exit 1
}

Write-Host "==> Starting Postgres and SeaweedFS (docker compose up -d)..."
Push-Location $DocintRoot
try {
    docker compose up -d
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose up -d failed ($LASTEXITCODE)"
    }
}
finally {
    Pop-Location
}

Write-Host "==> Waiting for Postgres on 127.0.0.1:5432..."
$pgReady = $false
for ($i = 0; $i -lt 30; $i++) {
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $client.Connect("127.0.0.1", 5432)
        $client.Close()
        $pgReady = $true
        break
    }
    catch {
        Start-Sleep -Seconds 1
    }
}
if (-not $pgReady) {
    throw "Timed out waiting for Postgres on 127.0.0.1:5432"
}

Write-Host "==> Running alembic upgrade head..."
Push-Location $Backend
try {
    uv run --env-file .env alembic upgrade head
    if ($LASTEXITCODE -ne 0) {
        throw "alembic upgrade head failed ($LASTEXITCODE)"
    }
}
finally {
    Pop-Location
}

function Start-ServiceWindow {
    param(
        [string]$Title,
        [string]$WorkDir,
        [string]$Command
    )
    $cmdText = "`$Host.UI.RawUI.WindowTitle = '$Title'; Set-Location '$WorkDir'; $Command"
    Start-Process powershell -ArgumentList @("-NoExit", "-Command", $cmdText) | Out-Null
}

Write-Host "==> Launching API, Worker, Publisher, and Frontend in separate PowerShell windows..."
Start-ServiceWindow "DocInt API" $Backend "uv run --env-file .env python -m app.api.main"
Start-ServiceWindow "DocInt Worker" $Backend "uv run --env-file .env python -m app.jobs.worker"
Start-ServiceWindow "DocInt Publisher" $Backend "uv run --env-file .env python -m app.jobs.publisher"
Start-ServiceWindow "DocInt Frontend" $Frontend "pnpm dev"

Write-Host ""
Write-Host "DocInt local dev stack started:"
Write-Host "  Frontend UI : http://localhost:5173"
Write-Host "  Backend API : http://127.0.0.1:8000"
Write-Host "  API Docs    : http://127.0.0.1:8000/docs"
Write-Host "  SeaweedFS   : http://127.0.0.1:8333"
Write-Host "  Postgres    : 127.0.0.1:5432"
