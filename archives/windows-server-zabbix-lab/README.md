# Windows Server Zabbix Lab (Vagrant + Hyper-V Automation)

This repository contains a complete Infrastructure as Code (IaC) setup to spin up a single Windows Server virtual machine using the **Hyper-V** provider in Vagrant. It automates the baseline Windows configuration, service management, and installs the Zabbix Agent configured to communicate with a Zabbix monitoring server.

## Project Structure

```text
windows-server-zabbix-lab/
├── Vagrantfile               # Main Vagrant configuration file (Ruby)
├── README.md                 # Project documentation
├── config/
│   └── variables.yaml        # Key customization settings (YAML)
└── scripts/
    ├── common.ps1            # Shared utility functions (logging, validation)
    ├── configure-windows.ps1 # Baseline system configuration (hostname, firewall, features)
    └── install-zabbix-agent.ps1 # Silent download and configuration of Zabbix Agent
```

---

## Prerequisites

To run this project, your host system must meet the following requirements:

1. **Windows Pro, Enterprise, or Education Edition** (Hyper-V is not officially supported on Windows Home).
2. **Hyper-V Enabled**:
   - Open PowerShell as Administrator and run:
     ```powershell
     Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V -All
     ```
   - Restart your computer if prompted.
3. **Vagrant Installed**: Download and install Vagrant from [Vagrant's official website](https://developer.hashicorp.com/vagrant/downloads).
4. **Vagrant Hyper-V Provider**: The provider is included out-of-the-box with Vagrant, but Vagrant commands must be executed in an **elevated console** (run PowerShell/CMD as Administrator).

---

## Setup & Usage

### 1. Configure variables

Before running the VM, open `config/variables.yaml` and configure your settings:

```yaml
# Name of the Vagrant box image to use. Replace this with your custom box name.
WINDOWS_BOX_NAME: "MY_WINDOWS_SERVER_BOX"

# Virtual Machine settings
VM_NAME: "win-server-01"
VM_IP: "192.168.10.20"
VM_MEMORY: 4096
VM_CPU: 2

# IP address of your Zabbix server or proxy
ZABBIX_SERVER_IP: "192.168.10.15"
```

*Note: Ensure `WINDOWS_BOX_NAME` matches a Windows Server Vagrant box already installed on your system (e.g. added via `vagrant box add ...`) or a box available on Vagrant Cloud.*

### 2. Start the Virtual Machine

Open an **elevated terminal** (Administrator) and navigate to the project directory, then run:

```bash
vagrant up --provider=hyperv
```

During the initial run, Vagrant will:
1. Clone the specified Windows Server box using Hyper-V differencing disks (linked clones).
2. Create and configure a private network adapter on the VM with the static IP specified.
3. Set the VM hostname and system configurations via `configure-windows.ps1`.
4. Download, install, and configure the Zabbix Agent via `install-zabbix-agent.ps1`.

### 3. Stop the Virtual Machine

To gracefully shut down the virtual machine without losing its state:

```bash
vagrant halt
```

### 4. Destroy the Virtual Machine

To clean up and completely remove the virtual machine and all associated virtual hard disks from Hyper-V:

```bash
vagrant destroy -f
```

---

## Customization Details

You can modify the lab behavior by changing values in `config/variables.yaml` without editing the core scripts:

- **VM Resources**: Change `VM_MEMORY` (in MB) and `VM_CPU` (number of cores) to scale the guest VM up or down.
- **IP Address**: Update `VM_IP` to place the VM on a different subnet. Vagrant will automatically bind the adapter to the appropriate Hyper-V virtual switch.
- **Zabbix Server IP**: Update `ZABBIX_SERVER_IP` to match the IP of your Zabbix Server or Proxy. The installation script will automatically write this IP address to the `Server` and `ServerActive` properties of the Zabbix Agent configuration file.
- **Windows Box Image**: Update `WINDOWS_BOX_NAME` to use a different base image (e.g. a different version of Windows Server or a custom sysprepped template).

---

## Logging & Verification

Provisioning activities are recorded inside the virtual machine.
- Console outputs during provision are color-coded for success, info, warnings, and errors.
- Logs are appended to `C:\vagrant-provision.log` inside the VM. You can inspect this file to verify the successful configuration of Windows and Zabbix.
