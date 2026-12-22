$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$env:HF_REGISTRY_MODE = "2"
$env:HF_ENV_FILE = ".env.demo"
if (!(Test-Path ".env.demo")) {
    $prev = Join-Path $HOME "Documents\MedHarmoniQ_Review\.env.demo"
    $existing = Join-Path $HOME "Documents\MedHarmoniQ_Test\MedHarmoniQ_Gold\.env.demo"
    if (Test-Path $prev) { $existing = $prev }
    if (!(Test-Path $existing)) { $existing = Join-Path $HOME "Documents\bigdata-hf-dq\.env.demo" }
    $latest = Join-Path $HOME "Documents\MedHarmoniQ_Review_v2\.env.demo"
    if (Test-Path $latest) { $existing = $latest }
    $v3 = Join-Path $HOME "Documents\MedHarmoniQ_Review_v3\.env.demo"
    if (Test-Path $v3) { $existing = $v3 }
    $v4 = Join-Path $HOME "Documents\MedHarmoniQ_Review_v4\.env.demo"
    if (Test-Path $v4) { $existing = $v4 }
    $v5 = Join-Path $HOME "Documents\MedHarmoniQ_Review_v5\.env.demo"
    if (Test-Path $v5) { $existing = $v5 }
    $v6 = Join-Path $HOME "Documents\MedHarmoniQ_Review_v6\.env.demo"
    if (Test-Path $v6) { $existing = $v6 }
    $v7 = Join-Path $HOME "Documents\MedHarmoniQ_Review_v7\.env.demo"
    if (Test-Path $v7) { $existing = $v7 }
    if (Test-Path $existing) {
        Copy-Item -LiteralPath $existing -Destination ".env.demo"
    } else {
        $dataVolume = docker volume ls --quiet --filter "name=medharmoniq-demo_pgdata"
        if ($LASTEXITCODE -ne 0) { throw "Start Docker Desktop first." }
        if ($dataVolume) { throw "Existing database detected. Restore its .env.demo in this folder." }
        $password = [guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")
        @("POSTGRES_PASSWORD=$password","POSTGRES_USER=hf","POSTGRES_DB=hfregistry","HARMONIZER_MODE=heuristic","DECISION_BACKEND=heuristic","LLM_BACKEND=none") | Set-Content -Encoding ascii -Path ".env.demo"
    }
}
function Invoke-GoldCompose {
    docker compose --env-file .env.demo -p medharmoniq-demo -f docker-compose.cloud.yml @args
    if ($LASTEXITCODE -ne 0) { throw "Docker step failed. Read the message above." }
}
Invoke-GoldCompose config --quiet
Invoke-GoldCompose build app
Invoke-GoldCompose up -d --wait postgres
Invoke-GoldCompose run --rm --no-deps app python -m scripts.check_gold_review
Invoke-GoldCompose run --rm --no-deps app python -m scripts.check_source_review
Invoke-GoldCompose run --rm --no-deps app python -m scripts.check_manual_review
Invoke-GoldCompose up -d --no-build --wait app worker
Invoke-GoldCompose ps
$webUrl = Invoke-GoldCompose port app 8080
if ($webUrl -match ':(\d+)$') { Start-Process "http://localhost:$($Matches[1])" }
