# common.ps1 - Shared helper functions for Vagrant provisioning scripts

$LogPath = "C:\vagrant-provision.log"

function Write-Log {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory=$true)]
        [string]$Message,
        
        [Parameter(Mandatory=$false)]
        [ValidateSet('INFO', 'WARNING', 'ERROR', 'SUCCESS')]
        [string]$Level = 'INFO'
    )
    
    $Timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $FormattedMessage = "[$Timestamp] [$Level] $Message"
    
    # Choose color based on log level for console output
    $Color = switch ($Level) {
        'WARNING' { 'Yellow' }
        'ERROR'   { 'Red' }
        'SUCCESS' { 'Green' }
        default   { 'Cyan' }
    }
    
    Write-Host $FormattedMessage -ForegroundColor $Color
    
    try {
        # Ensure log file exists or create it
        $LogDir = Split-Path -Path $LogPath
        if (-not (Test-Path $LogDir)) {
            New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
        }
        $FormattedMessage | Out-File -FilePath $LogPath -Append -Encoding utf8
    } catch {
        Write-Warning "Failed to write log to ${LogPath}: $_"
    }
}

function Test-IsAdministrator {
    $Identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $Principal = New-Object Security.Principal.WindowsPrincipal($Identity)
    return $Principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Assert-Administrator {
    if (-not (Test-IsAdministrator)) {
        Write-Log "This script must be run as an Administrator. Aborting." "ERROR"
        Exit 1
    }
}

# Export functions so scripts dot-sourcing this file will have them
Export-ModuleMember -Function Write-Log, Test-IsAdministrator, Assert-Administrator
