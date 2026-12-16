@echo off
setlocal
cd /d "%~dp0"

if not exist "backend\.env" (
    echo Missing backend\.env. Copy backend\.env.example to backend\.env first.
    pause
    exit /b 1
)
if not exist ".env" (
    echo Missing .env. Copy .env.example to .env first.
    pause
    exit /b 1
)

findstr /R /C:"^AUTH_PASSWORD=change-me-in-local-dev$" "backend\.env" >nul 2>&1
if %errorlevel%==0 (
    echo Refusing to start: AUTH_PASSWORD in backend\.env is still change-me-in-local-dev.
    pause
    exit /b 1
)

echo [1/5] Checking Docker and starting Postgres + SeaweedFS...
docker info >nul 2>&1
if not %errorlevel%==0 (
    echo Docker daemon is not running. Please start Docker Desktop first.
    pause
    exit /b 1
)
docker compose up -d
if not %errorlevel%==0 (
    echo docker compose up -d failed.
    pause
    exit /b 1
)

echo [2/5] Running database migrations (alembic upgrade head)...
powershell -NoProfile -Command "for ($i=0; $i -lt 30; $i++) { try { $c = New-Object System.Net.Sockets.TcpClient('127.0.0.1', 5432); $c.Close(); exit 0 } catch { Start-Sleep -Seconds 1 } }; exit 1"
if not %errorlevel%==0 (
    echo Timed out waiting for Postgres on 127.0.0.1:5432.
    pause
    exit /b 1
)
uv --directory backend run --env-file .env alembic upgrade head
if not %errorlevel%==0 (
    echo alembic upgrade head failed.
    pause
    exit /b 1
)

echo [3/5] Starting Backend API, Worker, and Publisher...
start "DocInt API" /D "%~dp0backend" cmd /k "uv run --env-file .env python -m app.api.main"
start "DocInt Worker" /D "%~dp0backend" cmd /k "uv run --env-file .env python -m app.jobs.worker"
start "DocInt Publisher" /D "%~dp0backend" cmd /k "uv run --env-file .env python -m app.jobs.publisher"

echo [4/5] Starting Frontend UI on http://localhost:5173 ...
start "DocInt Web" /D "%~dp0frontend" cmd /k "pnpm dev"

echo [5/5] Opening browser at http://localhost:5173 ...
timeout /t 4 /nobreak >nul
start "" "http://localhost:5173"
endlocal
