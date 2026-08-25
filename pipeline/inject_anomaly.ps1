<#
.SYNOPSIS
    Injects controlled CPU/RAM stress scenarios into a Hyper-V guest VM,
    and logs exactly when it happened so the events can later be joined
    against metrics.db to build a labeled anomaly dataset.

.DESCRIPTION
    Uses PowerShell Direct (Invoke-Command -VMName) to run stress
    workloads *inside* the guest VM - no network/SSH needed, just
    Hyper-V integration services running in the guest (on by default
    for Windows guests).

.PARAMETER VM
    Name of the target VM (e.g. vm1, vm2, vm3) - must match the Zabbix
    host name so it joins correctly with metrics.db later.

.PARAMETER Scenario
    Which scenario to run. See the switch block below for the full list.

.PARAMETER Credential
    Credential to log into the guest VM (PowerShell Direct still needs
    valid guest credentials, even though there's no network involved).

.EXAMPLE
    .\inject_anomaly.ps1 -VM vm1 -Scenario CpuSpike
    .\inject_anomaly.ps1 -VM vm2 -Scenario RamLeak -Credential (Get-Credential)
#>

param(
    [Parameter(Mandatory = $true)]
    [string]$VM,

    [Parameter(Mandatory = $true)]
    [ValidateSet(
        "CpuSpike",       # 1: sudden 90-100% CPU, short burst
        "CpuSustained",   # 2: 60-70% CPU, longer duration
        "CpuRamp",        # 3: gradual 0->90% ramp over the duration
        "CpuPeriodic",    # 4: repeated short spikes
        "RamLeak",        # 5: gradual allocation, held (not released)
        "RamSudden",      # 6: instant large allocation, held, released
        "RamPressure",    # 7: push to 95%+ to force paging
        "Combined"        # 8: CPU + RAM stress together
    )]
    [string]$Scenario,

    [Parameter(Mandatory = $false)]
    [int]$DurationSeconds = 300,

    [Parameter(Mandatory = $false)]
    [System.Management.Automation.PSCredential]$Credential,

    [Parameter(Mandatory = $false)]
    [string]$LogPath = "anomalies_log.csv"
)

# ---------------------------------------------------------------------
# Ensure the log file exists with a header
# ---------------------------------------------------------------------
if (-not (Test-Path $LogPath)) {
    "vm_name,scenario,type,start_time,end_time,duration_seconds,target_intensity" |
        Out-File -FilePath $LogPath -Encoding utf8
}

function Write-AnomalyLog {
    param($VmName, $Scenario, $Type, $StartTime, $EndTime, $Duration, $Intensity)
    $quotedIntensity = '"' + ($Intensity -replace '"', '""') + '"'
    $line = "$VmName,$Scenario,$Type,$StartTime,$EndTime,$Duration,$quotedIntensity"
    Add-Content -Path $LogPath -Value $line
    Write-Host "Logged: $line"
}

if (-not $Credential) {
    Write-Host "Enter credentials for the guest VM ($VM):"
    $Credential = Get-Credential
}

$startTime = (Get-Date).ToUniversalTime()
$startIso = $startTime.ToString("yyyy-MM-dd HH:mm:ss")
Write-Host "=== Starting scenario '$Scenario' on $VM at $startIso UTC (duration ${DurationSeconds}s) ==="

# ---------------------------------------------------------------------
# CPU stress block - busy-loop workers, no external tools needed.
# Runs $Workers parallel jobs inside the guest each doing pointless
# floating point math to pin a core.
# ---------------------------------------------------------------------
$cpuStressScript = {
    param($Seconds, $Workers)
    $jobs = 1..$Workers | ForEach-Object {
        Start-Job -ScriptBlock {
            param($Seconds)
            $sw = [Diagnostics.Stopwatch]::StartNew()
            while ($sw.Elapsed.TotalSeconds -lt $Seconds) {
                $x = 0.0
                for ($i = 0; $i -lt 1000000; $i++) { $x += [Math]::Sqrt($i) }
            }
        } -ArgumentList $Seconds
    }
    $jobs | Wait-Job | Out-Null
    $jobs | Remove-Job
}

# Ramp variant: increases worker count in steps over the duration
$cpuRampScript = {
    param($Seconds)
    $steps = 5
    $stepDuration = [Math]::Max(1, [int]($Seconds / $steps))
    for ($s = 1; $s -le $steps; $s++) {
        $workers = $s * 2  # 2,4,6,8,10 workers -> increasing load
        $jobs = 1..$workers | ForEach-Object {
            Start-Job -ScriptBlock {
                param($Seconds)
                $sw = [Diagnostics.Stopwatch]::StartNew()
                while ($sw.Elapsed.TotalSeconds -lt $Seconds) {
                    $x = 0.0
                    for ($i = 0; $i -lt 500000; $i++) { $x += [Math]::Sqrt($i) }
                }
            } -ArgumentList $stepDuration
        }
        $jobs | Wait-Job | Out-Null
        $jobs | Remove-Job
    }
}

# Periodic variant: short bursts separated by idle gaps
$cpuPeriodicScript = {
    param($TotalSeconds, $BurstSeconds, $GapSeconds, $Workers)
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while ($sw.Elapsed.TotalSeconds -lt $TotalSeconds) {
        $jobs = 1..$Workers | ForEach-Object {
            Start-Job -ScriptBlock {
                param($Seconds)
                $end = (Get-Date).AddSeconds($Seconds)
                while ((Get-Date) -lt $end) {
                    $x = 0.0
                    for ($i = 0; $i -lt 500000; $i++) { $x += [Math]::Sqrt($i) }
                }
            } -ArgumentList $BurstSeconds
        }
        $jobs | Wait-Job | Out-Null
        $jobs | Remove-Job
        Start-Sleep -Seconds $GapSeconds
    }
}

# ---------------------------------------------------------------------
# RAM stress block - allocate byte arrays and hold a reference so GC
# can't reclaim them, for the requested duration.
# ---------------------------------------------------------------------
$ramStressScript = {
    param($Seconds, $TargetPercentOfFree, $Gradual)
    $os = Get-CimInstance Win32_OperatingSystem
    $freeMB = [math]::Floor($os.FreePhysicalMemory / 1024)
    $targetMB = [math]::Max(50, [math]::Floor($freeMB * ($TargetPercentOfFree / 100)))
    $chunkSizeMB = 50
    $totalChunks = [math]::Max(1, [int]($targetMB / $chunkSizeMB))
    $chunks = New-Object System.Collections.ArrayList
    $allocatedChunks = 0

    try {
        if ($Gradual) {
            $delayPerChunk = [Math]::Max(0.1, $Seconds / $totalChunks)
            for ($i = 0; $i -lt $totalChunks; $i++) {
                [void]$chunks.Add((New-Object byte[] ($chunkSizeMB * 1MB)))
                $allocatedChunks++
                Start-Sleep -Seconds $delayPerChunk
            }
        } else {
            for ($i = 0; $i -lt $totalChunks; $i++) {
                [void]$chunks.Add((New-Object byte[] ($chunkSizeMB * 1MB)))
                $allocatedChunks++
            }
            Start-Sleep -Seconds $Seconds
        }
        Write-Output "Allocated ${allocatedChunks}x${chunkSizeMB}MB (target was ${TargetPercentOfFree}% of ${freeMB}MB free)"
    } catch [System.OutOfMemoryException] {
        Write-Output "Hit real OOM after ${allocatedChunks}x${chunkSizeMB}MB - stopping early, holding what was allocated"
        Start-Sleep -Seconds ([Math]::Max(1, $Seconds / 2))
    }
    # chunks released when the job ends (non-gradual "sudden" scenario
    # already held for $Seconds above before this point)
}

# ---------------------------------------------------------------------
# Scenario dispatch
# ---------------------------------------------------------------------
switch ($Scenario) {
    "CpuSpike" {
        $intensity = "90-100% CPU, 8 workers"
        Invoke-Command -VMName $VM -Credential $Credential -ScriptBlock $cpuStressScript `
            -ArgumentList ([Math]::Min($DurationSeconds, 300)), 8
    }
    "CpuSustained" {
        $intensity = "60-70% CPU, 4 workers"
        Invoke-Command -VMName $VM -Credential $Credential -ScriptBlock $cpuStressScript `
            -ArgumentList $DurationSeconds, 4
    }
    "CpuRamp" {
        $intensity = "ramp 0->90% CPU over duration"
        Invoke-Command -VMName $VM -Credential $Credential -ScriptBlock $cpuRampScript `
            -ArgumentList $DurationSeconds
    }
    "CpuPeriodic" {
        $intensity = "1min bursts every 5min, 6 workers"
        Invoke-Command -VMName $VM -Credential $Credential -ScriptBlock $cpuPeriodicScript `
            -ArgumentList $DurationSeconds, 60, 240, 6
    }
    "RamLeak" {
        $intensity = "gradual alloc to 60% of free memory, held"
        Invoke-Command -VMName $VM -Credential $Credential -ScriptBlock $ramStressScript `
            -ArgumentList $DurationSeconds, 60, $true
    }
    "RamSudden" {
        $intensity = "instant alloc to 50% of free memory, held, released"
        Invoke-Command -VMName $VM -Credential $Credential -ScriptBlock $ramStressScript `
            -ArgumentList $DurationSeconds, 50, $false
    }
    "RamPressure" {
        $intensity = "aggressive alloc to 80% of free memory to force paging"
        Invoke-Command -VMName $VM -Credential $Credential -ScriptBlock $ramStressScript `
            -ArgumentList $DurationSeconds, 80, $false
    }
    "Combined" {
        $intensity = "CPU spike + RAM alloc (50% of free) together"
        $cpuJob = Start-Job -ScriptBlock {
            param($VM, $Cred, $Script, $Seconds)
            Invoke-Command -VMName $VM -Credential $Cred -ScriptBlock $Script -ArgumentList $Seconds, 6
        } -ArgumentList $VM, $Credential, $cpuStressScript, $DurationSeconds

        Invoke-Command -VMName $VM -Credential $Credential -ScriptBlock $ramStressScript `
            -ArgumentList $DurationSeconds, 50, $false

        $cpuJob | Wait-Job | Out-Null
        $cpuJob | Remove-Job
    }
}

$endTime = (Get-Date).ToUniversalTime()
$endIso = $endTime.ToString("yyyy-MM-dd HH:mm:ss")
$actualDuration = [int]($endTime - $startTime).TotalSeconds

Write-AnomalyLog -VmName $VM -Scenario $Scenario -Type $Scenario `
    -StartTime $startIso -EndTime $endIso -Duration $actualDuration -Intensity $intensity

Write-Host "=== Done. Scenario '$Scenario' on $VM ran for ${actualDuration}s (times logged in UTC) ==="