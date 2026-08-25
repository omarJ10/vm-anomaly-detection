# Projet : Monitoring Hyper-V via Zabbix (Stage Delice Danone)

## Contexte général

Omar est en stage chez Delice Danone (infrastructure monitoring). Objectif : répliquer sur Windows une configuration Zabbix déjà réalisée sur Linux Mint, pour monitorer un cluster Hyper-V (architecture avec un site principal "DCP" et un "Site de secours" reliés par Hyper-V Replica).

Architecture cible fournie par le tuto/superviseur (schéma manuscrit) :
- **DCP** : cluster Hyper-V (3 serveurs HV + baie de stockage) → réplication Hyper-V Replica → **Site de secours** (1 serveur de réplication)
- Objectif monitoring : découverte automatique (LLD) de la liste des VMs avec leur config (RAM, %CPU, stockage, état), sur les deux sites.

Environnement technique :
- Machine Windows d'Omar = serveur Hyper-V physique nommé **OMAR**
- Zabbix Server + PostgreSQL tournent en **Docker Desktop** sur cette même machine Windows
- Zabbix version : **7.4.12** (image `zabbix/zabbix-server-pgsql:alpine-7.4-latest`, repo officiel `zabbix-docker`, branche 7.4)
- Deux VMs de test créées dans Hyper-V Manager : **vm1** et **vm2** (Windows 10 Home installé sur les deux)

---

## Partie 1 — Installation Zabbix via Docker sur Windows

### Étapes suivies
```
cd C:\
git clone https://github.com/zabbix/zabbix-docker.git
cd zabbix-docker
git checkout 7.4
docker compose -f compose_pgsql.yaml up -d
```

### Problèmes rencontrés et résolus

1. **Blocage infini "PostgreSQL server is not available"** sur le conteneur `server-db-init`
   - Diagnostic réseau (`docker network inspect zabbix-docker_database`) : réseau OK, les deux conteneurs voyaient bien.
   - Vrai problème découvert : `docker logs zabbix-docker-postgres-server-1` montrait `password authentication failed for user "zabbix"`.
   - **Cause racine : fin de ligne CRLF (Windows) dans les fichiers secrets** `env_vars\.POSTGRES_USER` et `.POSTGRES_PASSWORD` (confirmé via `cat -A` → `zabbix^M$`). Git avait converti les LF en CRLF au clonage sur Windows, créant un rôle Postgres nommé littéralement `zabbix\r`.
   - **Fix** : réécriture des fichiers secrets sans retour à la ligne :
     ```powershell
     [System.IO.File]::WriteAllText("$PWD\env_vars\.POSTGRES_USER", "zabbix", [System.Text.Encoding]::ASCII)
     [System.IO.File]::WriteAllText("$PWD\env_vars\.POSTGRES_PASSWORD", "zabbix", [System.Text.Encoding]::ASCII)
     ```
   - Puis reset complet des données Postgres corrompues :
     ```powershell
     docker compose -f compose_pgsql.yaml down -v
     Remove-Item -Recurse -Force zbx_env\var\lib\postgresql\data
     docker compose -f compose_pgsql.yaml up -d
     ```
   - **Recommandation pour l'avenir** : ajouter un fichier `.gitattributes` à la racine du repo avec `* text=auto eol=lf` pour éviter que ça se reproduise après un futur `git clone`/`pull`.

2. **Conflit de port 80** avec XAMPP (Apache) déjà installé sur la machine.
   - Solution retenue : changer `ZABBIX_WEB_NGINX_HTTP_PORT=8080` dans `.env`, puis `docker compose -f compose_pgsql.yaml up -d --force-recreate zabbix-web-nginx-pgsql`.
   - Accès final : `http://localhost:8080` (identifiants par défaut Admin/zabbix, changés à la première connexion).

---

## Partie 2 — Monitoring de la machine hôte Windows (base)

- Installation Zabbix Agent 2 (`.msi`) sur la machine Windows (hostname configuré : `Windows-Host`).
- Ajout de l'hôte dans Zabbix (`Data collection → Hosts → Create host`) :
  - Host name : `Windows-Host`
  - Template : `Windows by Zabbix agent`
  - Interface Agent : **DNS name = `host.docker.internal`**, port `10050` (obligatoire car le serveur Zabbix tourne dans Docker Desktop — `127.0.0.1` depuis le conteneur pointerait vers lui-même, pas vers l'hôte Windows).
- Validation : disponibilité ZBX passée au vert, données CPU/RAM/disques remontant dans `Monitoring → Latest data`.

---

## Partie 3 — Découverte automatique des VMs Hyper-V (LLD) — Version 1 (obsolète, désactivée)

### Scripts PowerShell créés sur la machine hôte

Emplacement : `C:\Program Files\Zabbix Agent 2\scripts\`

**`vm_discovery.ps1`** — liste toutes les VMs Hyper-V au format JSON attendu par Zabbix LLD :
```powershell
$vms = Get-VM
$json = @{ data = @() }
foreach ($vm in $vms) {
    $json.data += @{
        "{#VM.NAME}" = $vm.Name
        "{#VM.ID}"   = $vm.Id.ToString()
    }
}
$json | ConvertTo-Json -Depth 3 -Compress
```

**`vm_info.ps1`** — récupère une métrique précise pour une VM donnée (version finale étendue, voir Partie 5).

**`hyperv.conf`** (dans `C:\Program Files\Zabbix Agent 2\zabbix_agent2.d\`) — fait le lien clé Zabbix → script PowerShell :
```
UserParameter=hyperv.vm.discovery,powershell.exe -NoProfile -ExecutionPolicy Bypass -File "C:\Program Files\Zabbix Agent 2\scripts\vm_discovery.ps1"
UserParameter=hyperv.vm.info[*],powershell.exe -NoProfile -ExecutionPolicy Bypass -File "C:\Program Files\Zabbix Agent 2\scripts\vm_info.ps1" -VMName "$1" -Metric "$2"
```

### Config Zabbix V1 (sur l'hôte `Windows-Host` directement)
- Discovery Rule `Hyper-V VM Discovery` (clé `hyperv.vm.discovery`) créée directement sur `Windows-Host`.
- 4 Item prototypes : State, CPU Usage, Memory Assigned, Storage Size (clé type `hyperv.vm.info[{#VM.NAME},state]`).
- 1 Trigger prototype : `VM {#VM.NAME} is down` (expression `last(...)=0`).
- Value Mapping `Hyper-V VM State` (0=Off, 1=Running) créé au niveau du host.

### Limite identifiée
Cette approche crée des **items** à l'intérieur d'un seul hôte (`Windows-Host`), donc toutes les VMs étaient mélangées dans le même hôte Zabbix. Impossible d'avoir une vraie liste de VMs cliquables avec dashboard individuel par VM — ce que le superviseur demandait explicitement.

### État actuel
Les 4 Item prototypes et le Trigger prototype de cette V1 ont été **désactivés** (pas supprimés) via "Create disabled" pour éviter la duplication de données avec la V2. Les problèmes actifs résiduels sur `Windows-Host` (ex: "VM vm1 is down") ont été fermés en désactivant les triggers concrets correspondants.

---

## Partie 4 — Restructuration : chaque VM = un hôte Zabbix indépendant (Version 2, active)

### Principe (pattern LLD standard avec Host prototypes)
Au lieu d'avoir des items multiples sur un seul hôte, chaque VM découverte devient un **hôte Zabbix à part entière**, avec son propre template attaché automatiquement. Cliquer sur une VM dans `Monitoring → Hosts` donne accès à ses données/graphiques/problèmes propres.

### Template créé : `Hyper-V VM Metrics`
Groupe : `Templates/Hyper-V`

**11 Items** (clé générique utilisant `{HOST.HOST}` — puisque l'hôte EST la VM) :
| Nom | Clé | Type | Unité |
|---|---|---|---|
| VM State | `hyperv.vm.info[{HOST.HOST},state]` | Numeric (unsigned) | Value map "Hyper-V VM State" |
| VM CPU Usage | `hyperv.vm.info[{HOST.HOST},cpu]` | Numeric (float) | % |
| VM Memory Assigned | `hyperv.vm.info[{HOST.HOST},memory]` | Numeric (unsigned) | B |
| VM Memory Usage GB | `hyperv.vm.info[{HOST.HOST},memorygb]` | Numeric (float) | GB |
| VM Memory Usage Percent | `hyperv.vm.info[{HOST.HOST},memorypercent]` | Numeric (float) | % |
| VM vCPU Count | `hyperv.vm.info[{HOST.HOST},vcpu]` | Numeric (unsigned) | — |
| VM Physical Host | `hyperv.vm.info[{HOST.HOST},host]` | Text | — |
| VM Storage Size | `hyperv.vm.info[{HOST.HOST},storage]` | Numeric (unsigned) | B |
| VM Provisioned Space | `hyperv.vm.info[{HOST.HOST},provisioned]` | Numeric (unsigned) | B |
| VM IPv4 Address | `hyperv.vm.info[{HOST.HOST},ipv4]` | Text | — |
| VM Guest OS | `hyperv.vm.info[{HOST.HOST},guestos]` | Text | — |

**1 Trigger** : `VM {HOST.NAME} is down`, expression `last(/Hyper-V VM Metrics/hyperv.vm.info[{HOST.HOST},state])=0`, sévérité Warning.

**1 Value Mapping** : `Hyper-V VM State` (0→Off, 1→Running), créé au niveau du template.

**1 Discovery Rule** (déplacée DANS le template, voir Partie 6) : `Hyper-V VM Discovery`, clé `hyperv.vm.discovery`, avec 1 **Host prototype** :
- Host name : `{#VM.NAME}`
- Template attaché au prototype : `Hyper-V VM Metrics` (le template s'auto-référence — chaque VM découverte reçoit le même template)
- Host group : `Virtual machines`
- Interface Agent : DNS `host.docker.internal`, port `10050`

**1 Template Dashboard** : `Hyper-V VM Overview` (voir Partie 6) — vue par VM individuelle avec widgets "Item value" pour chaque métrique + un graphique CPU/Mémoire.

### Résultat validé
`vm1` et `vm2` apparaissent comme deux hôtes Zabbix distincts dans `Data collection → Hosts`, chacun avec le template attaché, données remontant correctement (testé avec démarrage/arrêt réel des VMs, trigger d'alerte fonctionnel avec résolution automatique).

---

## Partie 5 — Script `vm_info.ps1` (version finale complète)

Fichier : `C:\Program Files\Zabbix Agent 2\scripts\vm_info.ps1`

```powershell
param(
    [string]$VMName,
    [string]$Metric
)

$vm = Get-VM -Name $VMName -ErrorAction SilentlyContinue

if (-not $vm) {
    Write-Output "0"
    exit
}

switch ($Metric) {
    "state" {
        if ($vm.State -eq "Running") { Write-Output 1 } else { Write-Output 0 }
    }

    "cpu" {
        Write-Output $vm.CPUUsage
    }

    "memory" {
        Write-Output $vm.MemoryAssigned
    }

    "memorygb" {
        Write-Output ([math]::Round($vm.MemoryAssigned / 1GB, 2))
    }

    "memorypercent" {
        try {
            $totalHostRAM = (Get-CimInstance -ClassName Win32_ComputerSystem).TotalPhysicalMemory
            $percent = [math]::Round(($vm.MemoryAssigned / $totalHostRAM) * 100, 2)
            Write-Output $percent
        }
        catch {
            Write-Output 0
        }
    }

    "vcpu" {
        Write-Output $vm.ProcessorCount
    }

    "host" {
        Write-Output $vm.ComputerName
    }

    "uptime" {
        Write-Output $vm.Uptime.TotalSeconds
    }

    "guestos" {
        try {
            $vmId = (Get-VM -Name $VMName).Id.Guid
            $cs   = Get-CimInstance -Namespace root\virtualization\v2 -ClassName Msvm_ComputerSystem -Filter "Name='$vmId'"
            $kvp  = Get-CimAssociatedInstance -InputObject $cs -ResultClassName Msvm_KvpExchangeComponent

            $osName = "Unknown"
            foreach ($item in $kvp.GuestIntrinsicExchangeItems) {
                $xml  = [xml]$item
                $name = ($xml.INSTANCE.PROPERTY | Where-Object { $_.NAME -eq 'Name' }).VALUE

                if ($name -eq 'OSName') {
                    $osName = ($xml.INSTANCE.PROPERTY | Where-Object { $_.NAME -eq 'Data' }).VALUE
                    break
                }
            }

            Write-Output $osName
        }
        catch {
            Write-Output "Unknown"
        }
    }

    "ipv4" {
        try {
            $ip = (Get-VMNetworkAdapter -VMName $VMName).IPAddresses |
                  Where-Object { $_ -match '^\d{1,3}(\.\d{1,3}){3}$' } |
                  Select-Object -First 1

            if ($ip) { Write-Output $ip } else { Write-Output "N/A" }
        }
        catch {
            Write-Output "N/A"
        }
    }

    "dnsname" {
        try {
            $dns = (Get-VMNetworkAdapter -VMName $VMName).DnsServers | Select-Object -First 1
            if ($dns) { Write-Output $dns } else { Write-Output "N/A" }
        }
        catch {
            Write-Output "N/A"
        }
    }

    "provisioned" {
        $disk = Get-VMHardDiskDrive -VMName $VMName | Select-Object -First 1

        if ($disk) {
            $vhd = Get-VHD -Path $disk.Path -ErrorAction SilentlyContinue
            if ($vhd) { Write-Output $vhd.Size } else { Write-Output 0 }
        }
        else {
            Write-Output 0
        }
    }

    "storage" {
        $disk = Get-VMHardDiskDrive -VMName $VMName | Select-Object -First 1

        if ($disk) {
            $vhd = Get-VHD -Path $disk.Path -ErrorAction SilentlyContinue
            if ($vhd) { Write-Output $vhd.FileSize } else { Write-Output 0 }
        }
        else {
            Write-Output 0
        }
    }

    default {
        Write-Output "unknown metric"
    }
}
```

### Points de débogage notables résolus
- **IPv4 = APIPA (169.254.x.x)** au départ → cause : adaptateur réseau des VMs non connecté à un Virtual Switch. Fix : `Settings → Network Adapter → Virtual Switch = "Default Switch"` sur vm1 et vm2. Résultat : vraie IP obtenue (ex: 192.168.107.118, plage NAT).
- **Guest OS = "Unknown" persistant** → `Msvm_KvpExchangeComponent` retournait un objet totalement vide même pour toutes les VMs de l'hôte (`Get-CimAssociatedInstance` vide), malgré `Get-VMIntegrationService` montrant les services à `Enabled: True / OK`. Résolu finalement après un **redémarrage complet des VMs** (`Restart-VM`) une fois Windows pleinement installé/démarré — les données KVP intrinsic ont fini par se peupler correctement. Fonctionne maintenant (`Windows 10 Home` remonté correctement pour vm1 et vm2).
- Tentative abandonnée : interroger l'OS via WinRM/CIM à distance avec credentials (`Enable-PSRemoting` + `Get-CimInstance -ComputerName ... -Credential`) — jugée trop complexe (gestion sécurisée des mots de passe) par rapport au gain, alors que la méthode KVP a fini par fonctionner nativement.

---

## Partie 6 — Dashboards

### Dashboard global : `Hyper-V Monitoring` (dans `Dashboards`, pas exportable nativement dans cette version de Zabbix)

**Widget 1 — "Hyper-V VMs - Overview"** (type widget : **Top hosts**)
- Host groups : `Virtual machines`
- Colonnes configurées (une ligne par VM) :
  - VM (Data: Host name)
  - État (item `VM State`, display as Text)
  - CPU (item `VM CPU Usage`, Numeric)
  - Mémoire (item `VM Memory Assigned`, Numeric)
  - Mémoire (%) (item `VM Memory Usage Percent`, Numeric)
  - Stockage (item `VM Storage Size`, Numeric)
  - Host physique (item `VM Physical Host`, Text)
  - vCPU (item `VM vCPU Count`, Numeric)
  - Mémoire (GB) (item `VM Memory Usage GB`, Numeric)
  - Espace provisionné (item `VM Provisioned Space`, Numeric)
  - IPv4 (item `VM IPv4 Address`, Text)
  - Guest OS (item `VM Guest OS`, Text)

**Widget 2 — "Alertes VMs"** (type : Problems)
- Host groups : `Virtual machines` (+ éventuellement anciens problèmes résiduels sur Windows-Host, fermés en désactivant les anciens triggers V1)

**Widget 3 — "Évolution Mémoire/CPU - vm1"** (type : Graph)
- ⚠️ **À corriger** : pointe encore vers les anciens items `Windows-Host: VM vm1 - CPU Usage` (V1 désactivée). À remplacer par les items du nouvel hôte `vm1` (`VM CPU Usage`, `VM Memory Assigned` sur host `vm1`), ou à supprimer si redondant avec le Template Dashboard (voir ci-dessous).

### Template Dashboard : `Hyper-V VM Overview` (DANS le template `Hyper-V VM Metrics`, donc exportable/transférable avec lui)
- Accessible via `Monitoring → Hosts → [clique sur vm1 ou vm2] → onglet Dashboards`
- Widgets de type **Item value** (un par métrique, affiche automatiquement la donnée de l'hôte consulté, sans besoin de préciser un host cible) :
  - VM CPU Usage, VM State, VM Physical Host, VM Storage Size, VM Memory Usage GB, VM Memory Usage Percent, VM IPv4 Address, VM Guest OS
- Plus un widget **Graph** (CPU/Mémoire dans le temps, testé et fonctionnel)
- **Validé fonctionnel** : testé sur `vm1`, toutes les valeurs s'affichent correctement pour cet hôte spécifique.

---

## Partie 7 — Portabilité / export vers la production (EN COURS)

### Ce qui EST inclus dans l'export du Template `Hyper-V VM Metrics` (fichier .yaml)
- Les 11 items
- Le trigger
- Le Value Mapping
- Le Template Dashboard `Hyper-V VM Overview`
- **La Discovery Rule + Host prototype** (déplacés dans le template lors de la Partie 6 — c'était une demande explicite du superviseur : "on ne peut pas importer le fichier de host, il veut que le tableau de bord soit importé avec le fichier template")

### Ce qui N'EST PAS inclus (à refaire manuellement sur chaque nouvel environnement/serveur physique)
1. **Installation de Zabbix Agent 2** sur le nouveau serveur Hyper-V physique
2. **Copie manuelle des 3 fichiers** :
   - `C:\Program Files\Zabbix Agent 2\scripts\vm_discovery.ps1`
   - `C:\Program Files\Zabbix Agent 2\scripts\vm_info.ps1`
   - `C:\Program Files\Zabbix Agent 2\zabbix_agent2.d\hyperv.conf`
3. **Attacher le template importé** `Hyper-V VM Metrics` au nouvel hôte représentant le serveur physique (ex: futur host "Site de secours")
4. **Le dashboard global** `Hyper-V Monitoring` (widget Top hosts) — pas exportable nativement dans cette version de Zabbix (le bouton Export n'apparaît pas dans la liste des dashboards, contrairement aux templates). À recréer manuellement sur chaque environnement (10-15 min, procédure connue).

### Dernière action en cours au moment de la pause
Vérification que le bouton "Export" apparaît bien dans `Data collection → Templates` après avoir coché `Hyper-V VM Metrics`, pour télécharger le fichier `.yaml` final et vérifier son contenu (sections `discovery_rules:`, `dashboards:`, `items:`, `triggers:`).

---

## Récapitulatif des fichiers/objets à connaître

### Fichiers sur disque (machine Windows "OMAR")
| Fichier | Rôle |
|---|---|
| `C:\Program Files\Zabbix Agent 2\scripts\vm_discovery.ps1` | Liste les VMs Hyper-V en JSON pour LLD |
| `C:\Program Files\Zabbix Agent 2\scripts\vm_info.ps1` | Retourne une métrique précise pour une VM |
| `C:\Program Files\Zabbix Agent 2\zabbix_agent2.d\hyperv.conf` | UserParameters reliant clés Zabbix ↔ scripts |

### Objets Zabbix (base PostgreSQL, via UI)
| Objet | Emplacement |
|---|---|
| Template `Hyper-V VM Metrics` | `Data collection → Templates` |
| Host `Windows-Host` | Templates attachés : `Windows by Zabbix agent` + `Hyper-V VM Metrics` |
| Hosts `vm1`, `vm2` | Créés automatiquement par le Host prototype, groupe `Virtual machines` |
| Dashboard `Hyper-V Monitoring` | `Dashboards` (global, pas exportable nativement) |
| Dashboard `Hyper-V VM Overview` | Dans le Template (`Dashboards` du template, exportable) |

---

## Tâches restantes (TODO)

1. **Terminer l'export du Template** `Hyper-V VM Metrics` (vérifier présence du bouton Export, télécharger le `.yaml`, vérifier son contenu complet)
2. **Nettoyer le widget "Évolution Mémoire/CPU - vm1"** dans le dashboard global (pointe encore vers les anciens items désactivés de la V1 sur `Windows-Host`) — soit le corriger, soit le supprimer si redondant avec le Template Dashboard
3. **Documenter/recréer manuellement le dashboard global** `Hyper-V Monitoring` sur l'environnement de prod (procédure connue, ~10-15 min)
4. **Nettoyer les résidus de la V1** : vérifier qu'il ne reste plus de problèmes actifs fantômes liés aux anciens triggers désactivés sur `Windows-Host`
5. **Repasser l'intervalle de la Discovery Rule** à une valeur de prod raisonnable (actuellement 1h, était à 1m pendant les tests — déjà fait, à confirmer)
6. **Grande étape suivante (non commencée)** : configurer et répliquer toute cette architecture pour le **"Site de secours"** :
   - Mise en place technique de Hyper-V Replica entre le DCP et le site de secours (partie infrastructure, hors Zabbix)
   - Installer Zabbix Agent 2 sur le serveur physique du site de secours
   - Copier les 3 fichiers (scripts + conf)
   - Importer le Template `Hyper-V VM Metrics` (une fois exporté) sur ce nouvel environnement / l'attacher au nouvel hôte
   - Recréer le dashboard global adapté (ou étendre l'existant pour inclure les deux sites)
7. **Décider si le script `vm_info.ps1` doit gérer les cas multi-serveurs Hyper-V** (actuellement pensé pour tourner sur la machine hôte elle-même via `Get-VM`, ce qui suppose que l'agent Zabbix tourne bien sur CHAQUE serveur physique Hyper-V, pas de façon centralisée)

## Notes de contexte pour la suite de la conversation
- Omar communique en français, style direct/concis, veut des instructions étape par étape avec captures d'écran de validation à chaque fois.
- Approche pédagogique préférée : proposer une action, attendre la capture d'écran de confirmation, corriger si besoin, puis passer à l'étape suivante — jamais de gros bloc d'actions à faire d'un coup sans checkpoint.
- Le superviseur du stage est exigeant sur la portabilité de la config (d'où l'insistance sur "tout doit être dans le fichier template exporté").
