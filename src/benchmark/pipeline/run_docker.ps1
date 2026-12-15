param(
    [int[]]$Scales = @(100000),
    [int]$Seed = 42,
    [int]$GoldThreshold = 80,
    [string]$Reviewer = 'terminal-reviewer',
    [switch]$Offline,
    [ValidateSet('exploratory','gold_positive')][string]$Scenario = 'exploratory',
    [switch]$SyntheticReview,
    [string]$Image = 'hf-dq-vm:local'
)
$ErrorActionPreference = 'Stop'
$repoPath = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
$sessionId = (Get-Date).ToUniversalTime().ToString('yyyyMMdd_HHmmss') + '_' + [guid]::NewGuid().ToString('N').Substring(0,6)
$runPath = Join-Path $repoPath "outputs/runs/pipeline_benchmark/$sessionId"
New-Item -ItemType Directory -Path $runPath -Force | Out-Null
$networkName = "hf-pipeline-$sessionId"
$pgName = "hf-pipeline-pg-$sessionId"
$utf8 = New-Object System.Text.UTF8Encoding($false)
$oldEncoding = [Console]::OutputEncoding
[Console]::OutputEncoding = $utf8
$activeWorkers = New-Object System.Collections.Generic.List[string]
$phaseCounter = 0
$peakPg = 0.0
$peakWorker = 0.0
$peakTotal = 0.0

function Docker-Checked {
    param([string[]]$Arguments)
    $response = & docker @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Docker command failed: $($Arguments[0])" }
    return $response
}
function Write-JsonFile($Path, $Value) {
    [IO.File]::WriteAllText($Path, ($Value | ConvertTo-Json -Depth 30), $utf8)
}
function Docker-Logs([string]$Name, [int]$Tail = 0) {
    $ErrorActionPreference = 'Continue'
    $logArgs = @('logs')
    if ($Tail -gt 0) { $logArgs += @('--tail',"$Tail") }
    $logArgs += $Name
    & docker @logArgs 2>&1 | ForEach-Object { $_.ToString() }
}
function Memory-Bytes([string]$Value) {
    if ($Value -notmatch '^([0-9.]+)([A-Za-z]+)$') { throw 'Unknown Docker memory format' }
    $number = [double]::Parse($matches[1], [cultureinfo]::InvariantCulture)
    $factor = switch ($matches[2]) {
        'B' {1} 'kB' {1000} 'MB' {1000000} 'GB' {1000000000}
        'KiB' {1024} 'MiB' {1048576} 'GiB' {1073741824} default {throw 'Unknown memory unit'}
    }
    return $number * $factor
}
function Invoke-Phase {
    param([string]$Action, [string]$CasePath, [string]$ContainerCase, [int]$N)
    $script:phaseCounter++
    $workerName = "hf-pipeline-worker-$sessionId-$script:phaseCounter"
    $script:activeWorkers.Add($workerName)
    $dockerArgs = @('run','-d','--name',$workerName,'--network',$networkName,'--cpus','2',
        '--memory',"$($script:workerGB)g",'-e',"POSTGRES_HOST=$pgName",'-e','POSTGRES_PORT=5432',
        '-e','POSTGRES_USER=hf','-e','POSTGRES_PASSWORD=benchmark_local','-e','PYTHONUNBUFFERED=1',
        '--mount',"type=bind,source=$repoPath/src,target=/app/src,readonly",
        '--mount',"type=bind,source=$repoPath/config,target=/app/config,readonly",
        '--mount',"type=bind,source=$repoPath/outputs,target=/app/outputs")
    if (Test-Path -LiteralPath (Join-Path $repoPath '.env')) { $dockerArgs += @('--env-file',(Join-Path $repoPath '.env')) }
    # Explicit -e settings above take precedence over --env-file, regardless of argument order.
    $dockerArgs += @('--entrypoint','python',$Image,'src/benchmark/pipeline/eval_pipeline.py',$Action,
        '--case-dir',$ContainerCase,'--n',"$N",'--seed',"$Seed",'--gold-threshold',"$GoldThreshold",'--reviewer',$Reviewer)
    $dockerArgs += @('--scenario',$Scenario)
    if ($SyntheticReview) { $dockerArgs += '--synthetic-review' }
    if ($Offline) { $dockerArgs += '--offline' }
    Docker-Checked -Arguments $dockerArgs | Out-Null
    Write-Output "PHASE $Action N=$N"
    $lastLine = ''
    $phaseWorkerPeakBytes = 0.0
    do {
        $sampleUtc = (Get-Date).ToUniversalTime().ToString('o')
        $combined = 0.0
        foreach ($line in (Docker-Checked -Arguments @('stats','--no-stream','--format','{{json .}}',$pgName,$workerName))) {
            $stats = $line | ConvertFrom-Json
            $used = Memory-Bytes (($stats.MemUsage -split ' / ')[0])
            $combined += $used
            if ($stats.Name -eq $pgName) { $script:peakPg = [math]::Max($script:peakPg,$used) }
            else {
                $script:peakWorker = [math]::Max($script:peakWorker,$used)
                $phaseWorkerPeakBytes = [math]::Max($phaseWorkerPeakBytes,$used)
            }
            $record = @{timestamp_utc=$sampleUtc; action=$Action; n=$N; memory_bytes=$used; stats=$stats}
            [IO.File]::AppendAllText((Join-Path $runPath 'container_resources.jsonl'), (($record | ConvertTo-Json -Depth 5 -Compress)+"`n"),$utf8)
        }
        $script:peakTotal = [math]::Max($script:peakTotal,$combined)
        $latest = (Docker-Logs $workerName 1 | Out-String).Trim()
        if ($latest -and $latest -ne $lastLine) { Write-Output $latest; $lastLine=$latest }
        $running = Docker-Checked -Arguments @('inspect','--format','{{.State.Running}}',$workerName)
        if ($running -eq 'true') { Start-Sleep -Seconds 3 }
    } while ($running -eq 'true')
    [IO.File]::WriteAllText((Join-Path $CasePath "$Action.log"),(Docker-Logs $workerName | Out-String),$utf8)
    $code = [int](Docker-Checked -Arguments @('inspect','--format','{{.State.ExitCode}}',$workerName))
    $oom = Docker-Checked -Arguments @('inspect','--format','{{.State.OOMKilled}}',$workerName)
    if ($code -ne 0) {
        $statePath = Join-Path $CasePath 'state.json'
        if (Test-Path -LiteralPath $statePath) {
            $state = Get-Content -LiteralPath $statePath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($state.outcome -ne 'FAILED') {
                $state.outcome = 'CRASHED'
                $state | Add-Member -Force -NotePropertyName error -NotePropertyValue @{phase=$Action; exit_code=$code;
                    oom_killed=($oom -eq 'true'); worker_container_peak_sampled_bytes=$phaseWorkerPeakBytes}
                Write-JsonFile $statePath $state
            }
        }
        throw "Phase $Action failed: exit=$code OOMKilled=$oom. Logs were saved."
    }
}

try {
    if ($SyntheticReview -and ($Scenario -ne 'gold_positive' -or $GoldThreshold -ne 80)) {
        throw 'SyntheticReview requires the labelled gold_positive scenario and GoldThreshold=80'
    }
    if ($Scales | Where-Object { $_ -lt 100 -or $_ -gt 10000000 }) { throw 'Scales must be 100..10M' }
    if ($GoldThreshold -lt 0 -or $GoldThreshold -gt 100) { throw 'GoldThreshold must be 0..100' }
    $memoryBytes = [double](Docker-Checked -Arguments @('info','--format','{{.MemTotal}}'))
    $hostCpus = [int](Docker-Checked -Arguments @('info','--format','{{.NCPU}}'))
    if ($memoryBytes -lt 4GB) { throw 'Docker needs at least 4 GiB for this benchmark launcher' }
    $budgetGB = [math]::Min(15, [math]::Floor($memoryBytes / 1GB)-1)
    $pgGB = [math]::Max(1,[math]::Floor($budgetGB / 4))
    $script:workerGB = $budgetGB-$pgGB
    $environment = @{timestamp_utc=(Get-Date).ToUniversalTime().ToString('o'); scales=$Scales; seed=$Seed;
        gold_threshold=$GoldThreshold; scenario=$Scenario; synthetic_review=[bool]$SyntheticReview;
        offline=[bool]$Offline; docker_memory_bytes=$memoryBytes; docker_cpus=$hostCpus;
        postgres_memory_gib=$pgGB; worker_memory_gib=$script:workerGB; cpu_quota_per_container=2;
        reference_vm='4 vCPU, 16 GB RAM (SRS)';
        matches_docker_capacity=($hostCpus -eq 4 -and $memoryBytes -ge 15.5GB);
        qualification='Container quotas approximate workload limits; not proof of a dedicated reference VM.';
        sampling='Docker stats every approximately 4-6s; excludes inactive file cache; worker RSS every 0.1s';
        image_id=(Docker-Checked -Arguments @('image','inspect','--format','{{.Id}}',$Image))}
    Write-JsonFile (Join-Path $runPath 'environment.json') $environment
    Write-Output "RESULTS: $runPath"
    Write-Output "Docker: $hostCpus CPUs, $([math]::Round($memoryBytes/1GB,2)) GiB. Worker limit=$script:workerGB GiB; PostgreSQL=$pgGB GiB."
    if (-not $environment.matches_docker_capacity) { Write-Output 'NON_REFERENCE_ENVIRONMENT: compare observed values with SRS, but do not claim reference-VM acceptance.' }
    Docker-Checked -Arguments @('network','create',$networkName) | Out-Null
    Docker-Checked -Arguments @('run','-d','--name',$pgName,'--network',$networkName,'--cpus','2','--memory',"$($pgGB)g",'--shm-size','256m',
        '-e','POSTGRES_USER=hf','-e','POSTGRES_PASSWORD=benchmark_local','-e','POSTGRES_DB=postgres',
        'postgres:16','-c','shared_buffers=256MB','-c','work_mem=16MB','-c','max_wal_size=2GB','-c','track_io_timing=on') | Out-Null
    $ready = $false
    for ($attempt=0; $attempt -lt 30; $attempt++) {
        & docker exec $pgName pg_isready -U hf -d postgres *> $null
        if ($LASTEXITCODE -eq 0) { $ready=$true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'PostgreSQL startup failed' }
    foreach ($n in $Scales) {
        $casePath = Join-Path $runPath "n$n"
        New-Item -ItemType Directory -Path $casePath -Force | Out-Null
        $containerCase = "/app/outputs/runs/pipeline_benchmark/$sessionId/n$n"
        try {
            Invoke-Phase 'ingest' $casePath $containerCase $n
            Write-Output (Get-Content (Join-Path $casePath 'ingest.log') -Encoding UTF8 | Out-String)
            Write-Output "Review mapping.json and mapping_preview_*.csv in $casePath. You may edit mapping.json."
            if ($SyntheticReview) { Invoke-Phase 'approve_mapping' $casePath $containerCase $n }
            else {
                $decision = Read-Host 'Type MAP to approve this mapping, or STOP'
                if ($decision -cne 'MAP') { throw 'Stopped before mapping approval; files retained' }
            }
            Invoke-Phase 'propose' $casePath $containerCase $n
            $groups = Get-Content (Join-Path $casePath 'review_groups.json') -Raw -Encoding UTF8 | ConvertFrom-Json
            foreach ($group in $groups) {
                Write-Output "GROUP $($group.group_id) RULE=$($group.rule_id) OPS=$($group.operation_count) RISK=$($group.risk) CONF=$($group.confidence)"
                Write-Output $group.explanation
                Write-Output ($group.preview | ConvertTo-Json -Depth 8)
            }
            Write-Output "Full old/new operations: $casePath\review_ops. Samples above do not cover all rows. Review the full selected groups."
            if ($SyntheticReview) { Invoke-Phase 'approve_corrections' $casePath $containerCase $n }
            else {
                $selection = Read-Host 'Enter exact group IDs to approve, comma-separated, or NONE to leave all unchanged'
                $ids = @()
                $reason = ''
                if ($selection.Trim().ToUpperInvariant() -ne 'NONE') {
                    $ids = @($selection.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
                    if ($ids.Count -eq 0) { throw 'Enter NONE explicitly to skip correction' }
                    $reason = Read-Host 'Reason for applying the selected corrections (at least 8 characters)'
                }
                Write-JsonFile (Join-Path $casePath 'approval.json') @{group_ids=$ids; reviewer=$Reviewer; reason=$reason; timestamp_utc=(Get-Date).ToUniversalTime().ToString('o')}
            }
            Invoke-Phase 'review' $casePath $containerCase $n
            $state = Get-Content (Join-Path $casePath 'state.json') -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($state.outcome -eq 'WAIT_PUBLISH_REVIEW') {
                Write-Output "GOLD ELIGIBLE: $($state.gate.eligible)/$($state.gate.total) patients ($($state.gate.percent)%); threshold=$GoldThreshold%."
                if ($SyntheticReview) { Invoke-Phase 'publish' $casePath $containerCase $n }
                else {
                    $decision = Read-Host 'Type PUBLISH to release this benchmark snapshot, or SKIP'
                    if ($decision -ceq 'PUBLISH') { Invoke-Phase 'publish' $casePath $containerCase $n }
                    else {
                        $state.outcome = 'PUBLISH_SKIPPED_BY_OPERATOR'
                        Write-JsonFile (Join-Path $casePath 'state.json') $state
                    }
                }
            } else {
                Write-Output "GOLD BLOCKED: see gate.json. No threshold was lowered or gate bypassed."
                if ($SyntheticReview) { throw 'Positive fixture did not pass the real Gold Gate; inspect evidence' }
            }
        } finally {
            if (Test-Path (Join-Path $casePath 'state.json')) {
                try { Invoke-Phase 'report' $casePath $containerCase $n } catch { Write-Output "Report error: $_" }
                try { Invoke-Phase 'cleanup' $casePath $containerCase $n } catch { Write-Output "Database cleanup error: $_" }
            }
        }
    }
} catch {
    $failure = "RUNNER_ERROR: $_"
    [IO.File]::WriteAllText((Join-Path $runPath 'runner_error.txt'),$failure,$utf8)
    Write-Output $failure
} finally {
    $savedPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    foreach ($name in $activeWorkers) { & docker rm -f $name 2>&1 | Out-Null }
    [IO.File]::WriteAllText((Join-Path $runPath 'postgres.log'),(Docker-Logs $pgName | Out-String),$utf8)
    & docker rm -f -v $pgName 2>&1 | Out-Null
    & docker network rm $networkName 2>&1 | Out-Null
    $ErrorActionPreference = $savedPreference
    Write-JsonFile (Join-Path $runPath 'resource_summary.json') @{postgres_peak_sampled_bytes=$peakPg; worker_peak_sampled_bytes=$peakWorker;
        combined_peak_same_sample_bytes=$peakTotal; note='Whole run, including setup, review phases and exports; not pure agent memory.'}
    $bundle = New-Object System.Text.StringBuilder
    foreach ($filename in @('environment.json','resource_summary.json','runner_error.txt')) {
        $file = Join-Path $runPath $filename
        if (Test-Path $file) { [void]$bundle.AppendLine("=== $filename ==="); [void]$bundle.AppendLine([IO.File]::ReadAllText($file)) }
    }
    foreach ($file in (Get-ChildItem -LiteralPath $runPath -Filter analysis.txt -Recurse)) {
        [void]$bundle.AppendLine([IO.File]::ReadAllText($file.FullName))
        $stageFile = Join-Path $file.DirectoryName 'stage_metrics.csv'
        if (Test-Path $stageFile) { [void]$bundle.AppendLine('=== STAGE METRICS ==='); [void]$bundle.AppendLine([IO.File]::ReadAllText($stageFile)) }
    }
    $bundlePath = Join-Path $runPath 'analysis_bundle.txt'
    [IO.File]::WriteAllText($bundlePath,$bundle.ToString(),$utf8)
    Write-Output $bundle.ToString()
    Write-Output "COPY THIS FILE: $bundlePath"
    [Console]::OutputEncoding = $oldEncoding
}
if (Test-Path -LiteralPath (Join-Path $runPath 'runner_error.txt')) { exit 1 }
