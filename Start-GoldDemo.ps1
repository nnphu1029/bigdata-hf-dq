$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$env:HF_REGISTRY_MODE = "1"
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
    if (!(Test-Path $existing)) { throw "Missing .env.demo. Copy the original demo configuration into this folder." }
    Copy-Item -LiteralPath $existing -Destination ".env.demo"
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
Start-Process "http://localhost:8501"
