# configure-windows.ps1 - Windows baseline configuration provisioning script
param (
    [string]$TargetHostName = "win-server-01"
)

# Dot-source the common helpers
$ScriptDir = Split-Path -Path $MyInvocation.MyCommand.Definition -Parent
. "$ScriptDir\common.ps1"

Write-Log "Starting baseline Windows configuration..." "INFO"
Assert-Administrator

# 1. Set Hostname
$CurrentHostName = $env:COMPUTERNAME
if ($CurrentHostName -ne $TargetHostName) {
    Write-Log "Current hostname ($CurrentHostName) does not match target ($TargetHostName). Renaming..." "INFO"
    try {
        Rename-Computer -NewName $TargetHostName -Force -ErrorAction Stop
        Write-Log "Hostname successfully changed to $TargetHostName. A system reboot will be required to apply." "SUCCESS"
    } catch {
        Write-Log "Failed to change hostname: $_" "ERROR"
    }
} else {
    Write-Log "Hostname is already set to $TargetHostName. Skipping rename." "SUCCESS"
}

# 2. Configure Firewall
Write-Log "Configuring Windows Firewall..." "INFO"

# Allow ICMPv4 (Ping) Inbound
$IcmpRuleName = "Allow-ICMPv4-In"
if (-not (Get-NetFirewallRule -Name $IcmpRuleName -ErrorAction SilentlyContinue)) {
    try {
        New-NetFirewallRule -Name $IcmpRuleName -DisplayName "Allow ICMPv4-In (Ping)" `
            -Direction Inbound -Protocol ICMPv4 -IcmpType 8 -Action Allow -Enabled True -ErrorAction Stop | Out-Null
        Write-Log "Created firewall rule to allow ICMPv4 inbound (Ping)." "SUCCESS"
    } catch {
        Write-Log "Failed to create ICMP firewall rule: $_" "ERROR"
    }
} else {
    Write-Log "Firewall rule for ICMPv4 inbound is already present." "SUCCESS"
}

# Ensure WinRM ports (5985) are open and allowed
$WinRmRuleName = "WINRM-HTTP-In-TCP-NoScope"
if (-not (Get-NetFirewallRule -DisplayName "Windows Remote Management (HTTP-In)" -ErrorAction SilentlyContinue)) {
    try {
        Enable-NetFirewallRule -DisplayName "Windows Remote Management (HTTP-In)" -ErrorAction Stop
        Write-Log "Enabled Windows Remote Management (HTTP-In) firewall rule." "SUCCESS"
    } catch {
        Write-Log "Failed to enable WinRM firewall rule: $_" "ERROR"
    }
} else {
    Write-Log "WinRM firewall rules are already enabled." "SUCCESS"
}

# 3. Enable Required Services
Write-Log "Ensuring required services are running and set to automatic..." "INFO"
$RequiredServices = @("WinRM", "RemoteRegistry")

foreach ($Service in $RequiredServices) {
    $ServiceObj = Get-Service -Name $Service -ErrorAction SilentlyContinue
    if ($ServiceObj) {
        if ($ServiceObj.StartType -ne 'Automatic') {
            Set-Service -Name $Service -StartupType Automatic -ErrorAction SilentlyContinue
            Write-Log "Set service $Service startup type to Automatic." "SUCCESS"
        }
        if ($ServiceObj.Status -ne 'Running') {
            Start-Service -Name $Service -ErrorAction SilentlyContinue
            Write-Log "Started service $Service." "SUCCESS"
        } else {
            Write-Log "Service $Service is already running." "SUCCESS"
        }
    } else {
        Write-Log "Service $Service was not found on this system." "WARNING"
    }
}

# 4. Install Useful Windows Administration Tools
Write-Log "Checking for available Windows Administration features..." "INFO"

if (Get-Command Install-WindowsFeature -ErrorAction SilentlyContinue) {
    # We are on a Windows Server OS
    $FeaturesToInstall = @(
        "Telnet-Client",       # Extremely useful for testing network connectivity/ports
        "RSAT-AD-PowerShell"   # Active Directory PowerShell module for administration
    )
    
    foreach ($Feature in $FeaturesToInstall) {
        $FeatureStatus = Get-WindowsFeature -Name $Feature -ErrorAction SilentlyContinue
        if ($FeatureStatus) {
            if ($FeatureStatus.InstallState -ne "Installed") {
                Write-Log "Installing Windows Server Feature: $Feature..." "INFO"
                try {
                    Install-WindowsFeature -Name $Feature -ErrorAction Stop | Out-Null
                    Write-Log "Successfully installed $Feature." "SUCCESS"
                } catch {
                    Write-Log "Failed to install Windows Server Feature ${Feature}: $_" "ERROR"
                }
            } else {
                Write-Log "Windows Server Feature $Feature is already installed." "SUCCESS"
            }
        } else {
            Write-Log "Windows Server Feature $Feature is not available for installation." "WARNING"
        }
    }
} else {
    Write-Log "Install-WindowsFeature cmdlet is not available. Skipping Server Feature installation (non-Server OS or missing module)." "INFO"
}

Write-Log "Baseline Windows configuration completed." "SUCCESS"
