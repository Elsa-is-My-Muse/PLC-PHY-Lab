param(
    [string]$RadiocondaRoot = 'D:/000_soft/radioconda',
    [ValidateSet(30, 40)][int]$HighMHz = 30,
    [double]$SnapshotAfter = 0,
    [switch]$Metrics,
    [string]$Replay = ''
)
$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$PythonExecutable = Join-Path $RadiocondaRoot 'pythonw.exe'
$SweepExecutable = Join-Path $RadiocondaRoot 'Library/bin/hackrf_sweep.exe'
$ViewerScript = Join-Path $ProjectRoot 'sdr/live/homeplug_sweep.py'
foreach ($RequiredPath in @($PythonExecutable, $SweepExecutable, $ViewerScript)) {
    if (-not (Test-Path -LiteralPath $RequiredPath)) { throw "Required path missing: $RequiredPath" }
}
$OriginalPath = $env:PATH
try {
    $env:PATH = "$RadiocondaRoot;$(Join-Path $RadiocondaRoot 'Library/bin');$OriginalPath"
    # The visible window is the requested interactive viewer; no console is needed.
    $Arguments = @(('"' + $ViewerScript + '"'), '--hackrf-sweep', ('"' + $SweepExecutable + '"'), '--high-mhz', "$HighMHz", '--snapshot-after', "$SnapshotAfter")
    if ($Replay) {
        $Session = (Resolve-Path -LiteralPath $Replay).Path
        $Arguments += @('--replay', ('"' + $Session + '"'))
    } elseif ($Metrics) {
        $Arguments += '--metrics'
    } else {
        $Arguments += '--autostart'
    }
    $ViewerProcess = Start-Process -FilePath $PythonExecutable -ArgumentList $Arguments -WorkingDirectory $ProjectRoot -WindowStyle Normal -PassThru
    Write-Output "PLC viewer started (PID $($ViewerProcess.Id))."
}
finally {
    $env:PATH = $OriginalPath
}
