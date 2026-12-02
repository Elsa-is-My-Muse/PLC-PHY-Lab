param(
    [string]$RadiocondaRoot = 'D:/000_soft/radioconda',
    [string]$CaptureRoot = 'D:/PLC-PHY-Lab-Captures',
    [string]$Session = '',
    [string]$OutputDirectory = '',
    [switch]$NoOpenReport
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExecutable = Join-Path $RadiocondaRoot 'python.exe'
$runtimeDirectory = Join-Path $projectRoot '.cache/hackrf-winusb-lab/runtime-2024-rawio-q32'
$templatePath = Join-Path $projectRoot '.cache/hpgp-emis-rx/hpgprx/ref-data/HPAV1.1HybridPreamble.float'
$originalPath = $env:PATH
$originalBlasThreads = $env:OPENBLAS_NUM_THREADS
$originalOmpThreads = $env:OMP_NUM_THREADS
$originalLocation = Get-Location
$resumeSweep = $false
$resumeHighMHz = 30
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
try {
    Set-Location -LiteralPath $projectRoot
    foreach ($requiredPath in @($pythonExecutable, $templatePath)) {
        if (-not (Test-Path -LiteralPath $requiredPath)) { throw "Required path missing: $requiredPath" }
    }
    $env:PATH = "$runtimeDirectory;$RadiocondaRoot;$(Join-Path $RadiocondaRoot 'Library/bin');$originalPath"
    $env:OPENBLAS_NUM_THREADS = '1'
    $env:OMP_NUM_THREADS = '1'
    if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
        $OutputDirectory = Join-Path $projectRoot "data/processed/rf-metrics-$stamp"
    }
    $OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)
    if (Test-Path -LiteralPath $OutputDirectory) { throw "Output already exists: $OutputDirectory" }
    if ([string]::IsNullOrWhiteSpace($Session)) {
        if (-not (Test-Path -LiteralPath (Join-Path $runtimeDirectory 'runtime.json'))) {
            throw "Verified local RAW_IO runtime is required: $runtimeDirectory"
        }
        if (-not (Test-Path -LiteralPath $CaptureRoot -PathType Container)) {
            throw "Capture root is missing: $CaptureRoot"
        }
        $Session = Join-Path $CaptureRoot "rf-metrics-current-14mhz-$stamp"
        $viewers = @(Get-Process -Name pythonw -ErrorAction SilentlyContinue | Where-Object {
            $_.MainWindowTitle -like 'PLC-PHY-Lab | HackRF *'
        })
        # Match only our visible viewer; never stop unrelated GNU Radio programs.
        foreach ($viewer in $viewers) {
            $childSweep = Get-CimInstance Win32_Process -Filter "Name = 'hackrf_sweep.exe'" | Where-Object { $_.ParentProcessId -eq $viewer.Id }
            if ($childSweep) {
                if ($childSweep.CommandLine -match '-f\s+"?2:(30|40)') { $resumeHighMHz = [int]$Matches[1] }
                $resumeSweep = $true
            }
            if (-not $viewer.CloseMainWindow()) { throw 'Could not close the project sweep viewer' }
            if (-not $viewer.WaitForExit(5000)) { throw 'Project sweep viewer is still running' }
        }
        $activeReceivers = @(Get-CimInstance Win32_Process -Filter "Name = 'hackrf_sweep.exe' OR Name = 'hackrf_transfer.exe'")
        if ($activeReceivers.Count -gt 0) { throw 'HackRF is used by another receiver; close it before measurement' }
        $observations = [ordered]@{
            schema='plc-phy-lab.operator-observations.v1'
            planned_at=(Get-Date).ToString('o')
            plc_state='unknown; no current operator state supplied'
            state_independently_verified=$false
            rfid_state='standing user instruction: unpowered; not independently reverified'
            rfid_field_off_independently_verified=$false
            power_stage_state='unknown'
            connections_independently_verified=$false
            clamp_closure_independently_verified=$false
            purpose='bounded snapshot for uncalibrated PSD and conditional background/offset diagnostics'
            maximum_iq_bytes=96000000
        }
        $planDirectory = Join-Path $projectRoot '.cache/capture-plans'
        [IO.Directory]::CreateDirectory($planDirectory) | Out-Null
        $encodedObservations = $observations | ConvertTo-Json -Depth 5
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        [IO.File]::WriteAllText((Join-Path $planDirectory "rf-metrics-$stamp.local.json"), $encodedObservations, $utf8)
        try {
            & $pythonExecutable -m tools.record_rawio --runtime-dir $runtimeDirectory --mode on --output-dir $Session --seconds 3 --sample-rate 16000000 --center-hz 14000000 --bandwidth 15000000 --if-gain 32 --vga-gain 32 --stop-on-overrun
            if ($LASTEXITCODE -ne 0) { throw "Snapshot recorder failed ($LASTEXITCODE); inspect $Session" }
            [IO.File]::WriteAllText((Join-Path $Session 'operator-observations.local.json'), $encodedObservations, $utf8)
        }
        finally {
            if ($resumeSweep) {
                & (Join-Path $PSScriptRoot 'start_live_sweep.ps1') -RadiocondaRoot $RadiocondaRoot -HighMHz $resumeHighMHz
                $resumeSweep = $false
            }
        }
    }
    & $pythonExecutable -m tools.measure_rf_snapshot --session $Session --output-dir $OutputDirectory --template $templatePath
    if ($LASTEXITCODE -ne 0) { throw "Analysis failed ($LASTEXITCODE); no qualified result was declared" }
    Write-Output "Report: $(Join-Path $OutputDirectory 'report.html')"
    Write-Output "Raw IQ retained: $Session"
    if (-not $NoOpenReport) {
        Start-Process -FilePath (Join-Path $OutputDirectory 'report.html') -WindowStyle Normal
    }
}
catch {
    if (-not $NoOpenReport) {
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, 'PLC RF measurement') | Out-Null
    }
    throw
}
finally {
    if ($resumeSweep) {
        & (Join-Path $PSScriptRoot 'start_live_sweep.ps1') -RadiocondaRoot $RadiocondaRoot -HighMHz $resumeHighMHz
    }
    $env:PATH = $originalPath
    $env:OPENBLAS_NUM_THREADS = $originalBlasThreads
    $env:OMP_NUM_THREADS = $originalOmpThreads
    Set-Location -LiteralPath $originalLocation.Path
}