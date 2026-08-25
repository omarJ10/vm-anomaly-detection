# install-zabbix-agent.ps1 - Zabbix Agent installation provisioning script
param (
    [string]$ZabbixServerIp = "192.168.10.15",
    [string]$AgentHostName = "win-server-01",
    [string]$DownloadUrl = "https://cdn.zabbix.com/zabbix/binaries/stable/7.0/7.0.0/zabbix_agent-7.0.0-windows-amd64-openssl.msi"
)

# Dot-source common helpers
$ScriptDir = Split-Path -Path $MyInvocation.MyCommand.Definition -Parent
. "$ScriptDir\common.ps1"

Write-Log "Starting Zabbix Agent installation process..." "INFO"
Assert-Administrator

# Define local paths
$TempDir = "C:\temp"
if (-not (Test-Path $TempDir)) {
    New-Item -ItemType Directory -Path $TempDir -Force | Out-Null
}
$LocalMsiPath = Join-Path $TempDir "zabbix_agent.msi"

# 1. Download the Zabbix Agent MSI automatically
Write-Log "Downloading Zabbix Agent from $DownloadUrl..." "INFO"
try {
    # Using TLS 1.2 to prevent download failures on older systems
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    
    # Simple check: if file exists, we can optionally redownload, but let's always redownload or verify size to be safe.
    # To keep it clean, we download the file using WebClient or Invoke-WebRequest
    $WebClient = New-Object System.Net.WebClient
    $WebClient.DownloadFile($DownloadUrl, $LocalMsiPath)
    
    if (Test-Path $LocalMsiPath) {
        $FileSize = (Get-Item $LocalMsiPath).Length
        Write-Log "Downloaded Zabbix Agent MSI successfully ($FileSize bytes)." "SUCCESS"
    } else {
        throw "MSI file not found after download."
    }
} catch {
    Write-Log "Failed to download Zabbix Agent MSI: $_" "ERROR"
    Exit 1
}

# 2. Install silently
Write-Log "Installing Zabbix Agent silently..." "INFO"
Write-Log "Configuration settings: Server=$ZabbixServerIp, Hostname=$AgentHostName" "INFO"

# Build msiexec arguments.
# SERVER: IP address of Zabbix Server (passive checks)
# SERVERACTIVE: IP address of Zabbix Server (active checks)
# HOSTNAME: Unique agent hostname
# ENABLEPATH=1: Add Zabbix Agent to system PATH
$Arguments = "/i `"$LocalMsiPath`" /qn /norestart SERVER=`"$ZabbixServerIp`" SERVERACTIVE=`"$ZabbixServerIp`" HOSTNAME=`"$AgentHostName`" ENABLEPATH=1"

try {
    Write-Log "Executing: msiexec.exe $Arguments" "INFO"
    $Process = Start-Process -FilePath "msiexec.exe" -ArgumentList $Arguments -Wait -NoNewWindow -PassThru
    
    # 0 = Success, 3010 = Success (Reboot required)
    if ($Process.ExitCode -eq 0 -or $Process.ExitCode -eq 3010) {
        Write-Log "Zabbix Agent installation completed with exit code $($Process.ExitCode)." "SUCCESS"
    } else {
        Write-Log "Zabbix Agent installation failed with exit code $($Process.ExitCode)." "ERROR"
        Exit 1
    }
} catch {
    Write-Log "An error occurred during silent installation: $_" "ERROR"
    Exit 1
}

# 3. Open Firewall Port if needed (Port 10050)
Write-Log "Configuring firewall for Zabbix Agent (port 10050)..." "INFO"
$FirewallRuleName = "Zabbix-Agent-In-TCP"
if (-not (Get-NetFirewallRule -Name $FirewallRuleName -ErrorAction SilentlyContinue)) {
    try {
        New-NetFirewallRule -Name $FirewallRuleName -DisplayName "Zabbix Agent (TCP-In 10050)" `
            -Direction Inbound -Protocol TCP -LocalPort 10050 -Action Allow -Enabled True -ErrorAction Stop | Out-Null
        Write-Log "Created firewall rule to allow inbound Zabbix Agent traffic (TCP 10050)." "SUCCESS"
    } catch {
        Write-Log "Failed to create Zabbix firewall rule: $_" "ERROR"
    }
} else {
    Write-Log "Firewall rule for Zabbix Agent (TCP-In 10050) is already present." "SUCCESS"
}

# 4. Enable and Start service, then verify status
Write-Log "Verifying Zabbix Agent Service..." "INFO"
$ServiceName = "Zabbix Agent"
$Service = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue

if ($Service) {
    try {
        # Enable the service
        Set-Service -Name $ServiceName -StartupType Automatic -ErrorAction Stop
        Write-Log "Set service $ServiceName startup type to Automatic." "SUCCESS"
        
        # Start the service
        if ($Service.Status -ne 'Running') {
            Start-Service -Name $ServiceName -ErrorAction Stop
            Write-Log "Started service $ServiceName." "SUCCESS"
        } else {
            # If already running, let's restart it to apply any new configuration
            Restart-Service -Name $ServiceName -ErrorAction Stop
            Write-Log "Restarted service $ServiceName to apply new configurations." "SUCCESS"
        }
        
        # Get final status
        $ServiceStatus = Get-Service -Name $ServiceName
        Write-Log "Service '$ServiceName' is current status: $($ServiceStatus.Status)." "SUCCESS"
    } catch {
        Write-Log "Failed to configure or start service ${ServiceName}: $_" "ERROR"
        Exit 1
    }
} else {
    Write-Log "Zabbix Agent service could not be found after installation." "ERROR"
    Exit 1
}

# Cleanup the downloaded installer
if (Test-Path $LocalMsiPath) {
    Remove-Item $LocalMsiPath -Force -ErrorAction SilentlyContinue
    Write-Log "Cleaned up temporary installer from $LocalMsiPath." "INFO"
}

Write-Log "Zabbix Agent installation and configuration finished successfully." "SUCCESS"
