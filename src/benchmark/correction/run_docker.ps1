param(
    [int[]]$Scales = @(100000, 1000000, 10000000),
    [int[]]$Seeds = @(42, 43, 44),
    [string[]]$Modes = @('rule_only', 'rule_llm'),
    [string]$Image = 'hf-dq-vm:local',
    [int]$ErrorPeriod = 20
)
$ErrorActionPreference = 'Stop'
$repoPath = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
$sessionId = (Get-Date).ToUniversalTime().ToString('yyyyMMdd_HHmmss') + '_' + [guid]::NewGuid().ToString('N').Substring(0, 6)
$runPath = Join-Path $repoPath "outputs/runs/correction_benchmark/$sessionId"
New-Item -ItemType Directory -Path $runPath -Force | Out-Null
$networkName = "hf-correction-$sessionId"
$pgName = "hf-correction-pg-$sessionId"
$workerName = "hf-correction-worker-$sessionId"
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Invoke-DockerChecked {
    param([string[]]$Arguments)
    $response = & docker @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Docker command failed: $($Arguments[0])" }
    return $response
}

function Convert-MemoryBytes([string]$Value) {
    if ($Value -notmatch '^([0-9.]+)([A-Za-z]+)$') { throw 'Unknown Docker memory unit' }
    $number = [double]::Parse($matches[1], [cultureinfo]::InvariantCulture)
    $factor = switch ($matches[2]) {
        'B' {1} 'kB' {1000} 'MB' {1000000} 'GB' {1000000000}
        'KiB' {1024} 'MiB' {1048576} 'GiB' {1073741824} default {throw 'Unknown Docker memory unit'}
    }
    return $number * $factor
}

$peakPg = 0.0
$peakWorker = 0.0
$peakCombined = 0.0
try {
    $environment = [ordered]@{
        image = $Image
        image_id = (Invoke-DockerChecked -Arguments @('image', 'inspect', '--format', '{{.Id}}', $Image))
        docker_resources = (Invoke-DockerChecked -Arguments @('info', '--format', '{{json .MemTotal}} {{json .NCPU}}'))
        postgres_memory_limit = '3GiB'
        worker_memory_limit = '4GiB'
        resource_sampling = 'docker stats --no-stream, every approximately 5-7 seconds; whole run including setup'
        memory_semantics = 'Docker CLI memory usage excludes inactive file cache on Linux; not PostgreSQL process RSS'
        scales = $Scales
        seeds = $Seeds
        modes = $Modes
    }
    [IO.File]::WriteAllText((Join-Path $runPath 'environment.json'), ($environment | ConvertTo-Json -Depth 6), $utf8)
    Invoke-DockerChecked -Arguments @('network', 'create', $networkName) | Out-Null
    Invoke-DockerChecked -Arguments @('run', '-d', '--name', $pgName, '--network', $networkName,
        '--memory', '3g', '--shm-size', '256m', '-e', 'POSTGRES_USER=hf', '-e', 'POSTGRES_PASSWORD=benchmark_local',
        '-e', 'POSTGRES_DB=postgres', 'postgres:16', '-c', 'shared_buffers=256MB', '-c', 'work_mem=16MB',
        '-c', 'max_wal_size=2GB', '-c', 'track_io_timing=on') | Out-Null
    $ready = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        & docker exec $pgName pg_isready -U hf -d postgres *> $null
        if ($LASTEXITCODE -eq 0) { $ready = $true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'Benchmark PostgreSQL did not become ready' }
    $workerArgs = @('run', '-d', '--name', $workerName, '--network', $networkName, '--memory', '4g',
        '--env-file', (Join-Path $repoPath '.env'), '-e', "POSTGRES_HOST=$pgName", '-e', 'POSTGRES_PORT=5432',
        '-e', 'POSTGRES_USER=hf', '-e', 'POSTGRES_PASSWORD=benchmark_local', '-e', 'PYTHONUNBUFFERED=1',
        '--mount', "type=bind,source=$repoPath/src,target=/app/src,readonly",
        '--mount', "type=bind,source=$repoPath/config,target=/app/config,readonly",
        '--mount', "type=bind,source=$repoPath/outputs,target=/app/outputs", '--entrypoint', 'python', $Image,
        'src/benchmark/correction/eval_correction.py', '--output-dir', "/app/outputs/runs/correction_benchmark/$sessionId/results",
        '--error-period', "$ErrorPeriod", '--scales')
    $workerArgs += @($Scales | ForEach-Object { "$_" })
    $workerArgs += '--seeds'
    $workerArgs += @($Seeds | ForEach-Object { "$_" })
    $workerArgs += '--modes'
    $workerArgs += $Modes
    Invoke-DockerChecked -Arguments $workerArgs | Out-Null
    Write-Output "Benchmark started. Results: $runPath"
    $lastLog = ''
    do {
        $sampleUtc = (Get-Date).ToUniversalTime().ToString('o')
        $samples = Invoke-DockerChecked -Arguments @('stats', '--no-stream', '--format', '{{json .}}', $pgName, $workerName)
        $combined = 0.0
        foreach ($line in $samples) {
            $sample = $line | ConvertFrom-Json
            $used = Convert-MemoryBytes (($sample.MemUsage -split ' / ')[0])
            if ($sample.Name -eq $pgName) { $peakPg = [math]::Max($peakPg, $used) }
            if ($sample.Name -eq $workerName) { $peakWorker = [math]::Max($peakWorker, $used) }
            $combined += $used
            $record = @{timestamp_utc = $sampleUtc; container = $sample.Name; memory_bytes = $used; stats = $sample}
            [IO.File]::AppendAllText((Join-Path $runPath 'container_resources.jsonl'), (($record | ConvertTo-Json -Compress -Depth 5) + "`n"), $utf8)
        }
        $peakCombined = [math]::Max($peakCombined, $combined)
        $latest = (& docker logs --tail 1 $workerName 2>&1 | Out-String).Trim()
        if ($latest -and $latest -ne $lastLog) { Write-Output $latest; $lastLog = $latest }
        $running = Invoke-DockerChecked -Arguments @('inspect', '--format', '{{.State.Running}}', $workerName)
        if ($running -eq 'true') { Start-Sleep -Seconds 5 }
    } while ($running -eq 'true')
    $exitCode = [int](Invoke-DockerChecked -Arguments @('inspect', '--format', '{{.State.ExitCode}}', $workerName))
    $resourceSummary = @{postgres_peak_sampled_bytes = $peakPg; worker_peak_sampled_bytes = $peakWorker;
        combined_peak_same_sample_bytes = $peakCombined; worker_exit_code = $exitCode}
    [IO.File]::WriteAllText((Join-Path $runPath 'resource_summary.json'), ($resourceSummary | ConvertTo-Json), $utf8)
    if ($exitCode -ne 0) { throw "Benchmark completed with failed/degraded cases (exit=$exitCode). Inspect results." }
    Write-Output "Completed: $runPath"
} finally {
    & docker logs $workerName 2>&1 | Out-File -Encoding utf8 (Join-Path $runPath 'docker.log')
    # Names are unique to this invocation; remove only resources created above.
    & docker rm -f $workerName 2>&1 | Out-Null
    & docker rm -f -v $pgName 2>&1 | Out-Null
    & docker network rm $networkName 2>&1 | Out-Null
}
