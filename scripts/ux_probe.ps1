param(
    [int]$MainPid = 0,
    [string]$Label = 'unlabeled',
    [int]$Seconds = 20,
    [int]$IntervalMs = 1000,
    [string]$OutFile = ''
)
$ErrorActionPreference = 'Stop'
$all = @(Get-Process MemWise -ErrorAction SilentlyContinue | Where-Object { $_.Id -ne 14684 })
if ($MainPid -gt 0) { $p = $all | Where-Object { $_.Id -eq $MainPid } | Select-Object -First 1 }
else { $p = $all | Sort-Object WorkingSet64 -Descending | Select-Object -First 1 }
if (-not $p) { throw 'MemWise main process not found' }
$mode = 'unknown'
try {
    $log = Join-Path (Split-Path $PSScriptRoot -Parent) 'data\memwise.log'
    $tail = Get-Content -LiteralPath $log -Encoding UTF8 -Tail 300 -ErrorAction SilentlyContinue
    for ($i = $tail.Count - 1; $i -ge 0; $i--) { if ($tail[$i] -match '^D\|mode=([^|]+)\|') { $mode = $Matches[1]; break } }
} catch {}
$cores = [Environment]::ProcessorCount
$rows = @()
for ($i = 0; $i -lt $Seconds; $i++) {
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $c0 = $p.TotalProcessorTime.TotalMilliseconds
    Start-Sleep -Milliseconds $IntervalMs
    $p.Refresh()
    $sw.Stop()
    $c1 = $p.TotalProcessorTime.TotalMilliseconds
    $wall = $sw.Elapsed.TotalMilliseconds
    $dc = [Math]::Max(0, $c1 - $c0)
    $rows += [pscustomobject]@{
        timestamp = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss.fff')
        pid = $p.Id; label = $Label; mode = $mode; wall_ms = [Math]::Round($wall,1)
        cpu_ms = [Math]::Round($dc,2)
        cpu_pct_onecore = if ($wall -gt 0) { [Math]::Round(100*$dc/$wall,3) } else { 0 }
        cpu_pct_machine = if ($wall -gt 0) { [Math]::Round(100*$dc/($wall*$cores),3) } else { 0 }
        ws_mb = [Math]::Round($p.WorkingSet64/1MB,2)
        private_mb = [Math]::Round($p.PrivateMemorySize64/1MB,2)
        threads = $p.Threads.Count; handles = $p.HandleCount
    }
}
$avgCore = [Math]::Round(($rows | Measure-Object cpu_pct_onecore -Average).Average,3)
$maxCore = [Math]::Round(($rows | Measure-Object cpu_pct_onecore -Maximum).Maximum,3)
$avgWs = [Math]::Round(($rows | Measure-Object ws_mb -Average).Average,2)
$avgPriv = [Math]::Round(($rows | Measure-Object private_mb -Average).Average,2)
if ($OutFile) { $rows | Export-Csv -LiteralPath $OutFile -NoTypeInformation -Encoding UTF8 }
Write-Output ('UXPROBE label={0} pid={1} mode={2} samples={3} cores={4} avg_cpu_onecore={5}% max_cpu_onecore={6}% avg_ws_mb={7} avg_private_mb={8} threads_last={9} handles_last={10}' -f $Label,$p.Id,$mode,$rows.Count,$cores,$avgCore,$maxCore,$avgWs,$avgPriv,$rows[-1].threads,$rows[-1].handles)
Write-Output ('first_sample_cpu_onecore={0}% first_sample_ws_mb={1} first_sample_private_mb={2}' -f $rows[0].cpu_pct_onecore,$rows[0].ws_mb,$rows[0].private_mb)
