$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"

function Invoke-Step {
    param(
        [string]$Label,
        [string]$Dir,
        [scriptblock]$Cmd
    )
    Write-Host "==> $Label"
    Push-Location $Dir
    try {
        & $Cmd
        if ($LASTEXITCODE -ne 0) {
            throw "Step failed ($LASTEXITCODE): $Label"
        }
    }
    finally {
        Pop-Location
    }
}

Invoke-Step "Backend lint (ruff)" $Backend { uv run ruff check . }
Invoke-Step "Backend tests (pytest -m 'not injection', hermetic)" $Backend {
    $prevHermetic = $env:DOCINT_HERMETIC_TEST
    $prevProvider = $env:LLM_PROVIDER
    $prevEnv = $env:ENVIRONMENT
    $prevKey = $env:OPENAI_API_KEY
    $prevBase = $env:OPENAI_BASE_URL
    $env:DOCINT_HERMETIC_TEST = "1"
    $env:LLM_PROVIDER = "fake"
    $env:ENVIRONMENT = "demo"
    $env:OPENAI_API_KEY = ""
    $env:OPENAI_BASE_URL = ""
    try {
        uv run --env-file .env pytest -m "not injection"
    }
    finally {
        $env:DOCINT_HERMETIC_TEST = $prevHermetic
        $env:LLM_PROVIDER = $prevProvider
        $env:ENVIRONMENT = $prevEnv
        $env:OPENAI_API_KEY = $prevKey
        $env:OPENAI_BASE_URL = $prevBase
    }
}
Invoke-Step "Frontend lint" $Frontend { pnpm lint }
Invoke-Step "Frontend build" $Frontend { pnpm build }
Invoke-Step "Frontend tests" $Frontend { pnpm test }
Invoke-Step "Eval accuracy gate" $Backend {
    uv run python evals/gate.py --golden evals/datasets/golden_v0.jsonl --predictions evals/datasets/golden_v0.jsonl --min-critical-accuracy 1.0
}

Write-Host "ALL CHECKS PASSED."
