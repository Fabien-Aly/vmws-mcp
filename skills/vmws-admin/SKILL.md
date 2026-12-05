---
name: vmws-admin
description: Administrer les VM VMware Workstation de cet ordinateur avec le serveur MCP vmws (démarrer, snapshots, clones, scripts PowerShell/bash dans la VM, rôles Windows, Active Directory, jonction au domaine, paquets Linux). À utiliser dès qu'on parle de VM, VMware Workstation, lab, AD/contrôleur de domaine dans une VM.
---

# Administrer les VM avec vmws

Outils du serveur MCP `vmws` : `vm_list`, `vm_start`, `vm_stop`, `vm_reset`, `vm_suspend`,
`snapshot_list`, `snapshot_take`, `snapshot_revert`, `snapshot_delete`, `vm_clone`, `guest_ip`,
`guest_tools_state`, `guest_copy_to`, `guest_copy_from`, `vm_screenshot`, `guest_exec`, `guest_job`.

## Règles

1. **Snapshot d'abord.** Avant toute modification d'une VM (rôle, domaine, mise à jour) :
   `snapshot_take(vm, "avant-<action>-<date>")`. En cas d'échec, proposer `snapshot_revert` à l'utilisateur.
2. **Jamais de mot de passe en clair.** Dans un script, écrire `{{secret:NOM}}`. Si le secret manque,
   le serveur renvoie la commande à donner à l'utilisateur (`vmws-mcp set-secret NOM`) : la lui transmettre,
   ne jamais lui demander le mot de passe dans la conversation. Éviter l'apostrophe `'` dans ces secrets
   (ils sont insérés entre apostrophes en PowerShell).
3. **VM prête ?** Après `vm_start` ou `vm_reset`, appeler `guest_ip(vm, wait=true)` : il rend la main
   quand les VMware Tools répondent. Si un script échoue sans sortie, regarder `vm_screenshot`.
4. **Tâche longue ou qui redémarre** (installation de rôle, promotion AD, mises à jour) :
   `guest_exec(..., background=true)` puis `guest_job(job_id, wait_s=600)` jusqu'à `terminé`.
   Toujours demander au script de **ne pas redémarrer lui-même** (`-NoRebootOnCompletion`, `-Restart:$false`),
   puis redémarrer avec `vm_reset(vm)` (soft) une fois le code de retour lu.
5. **Code de retour ≠ 0 = échec.** Lire la sortie, expliquer, ne pas enchaîner l'étape suivante.
6. Les fichiers de l'hôte passent uniquement par le dossier d'échange (`guest_copy_to` / `guest_copy_from`,
   chemins relatifs).

## Prérequis côté VM

- VMware Tools installés et démarrés (`guest_tools_state` → `running`).
- Un compte invité avec mot de passe, enregistré par l'utilisateur :
  `vmws-mcp set-credential "<VM>" <compte>` (ou `"*"` pour toutes les VM).
- Windows : utiliser le compte **Administrateur intégré** pour les tâches d'administration. Un autre compte
  admin est filtré par l'UAC et les commandes élevées échouent (« accès refusé »).
- Linux : soit le compte `root`, soit `echo '{{secret:SUDO_NOM}}' | sudo -S <commande>`.

## Recette : créer une forêt Active Directory (Windows Server)

Paramètres à confirmer avec l'utilisateur : nom DNS du domaine (ex. `lab.local`), nom NetBIOS (`LAB`),
nom du serveur (`DC01`), IP fixe éventuelle. Secret requis : `DSRM_PASSWORD`.

1. `snapshot_take(vm, "avant-AD")`
2. Renommer (et IP fixe si demandé), sans redémarrage automatique :
   ```powershell
   Rename-Computer -NewName 'DC01' -Force
   # IP fixe (adapter) :
   # $if = (Get-NetAdapter | Where-Object Status -eq 'Up' | Select-Object -First 1).Name
   # New-NetIPAddress -InterfaceAlias $if -IPAddress 192.168.50.10 -PrefixLength 24 -DefaultGateway 192.168.50.2
   # Set-DnsClientServerAddress -InterfaceAlias $if -ServerAddresses 127.0.0.1
   ```
   puis `vm_reset(vm)` et `guest_ip(vm, wait=true)`.
3. Installer le rôle (background) :
   ```powershell
   Install-WindowsFeature AD-Domain-Services -IncludeManagementTools | Format-List
   ```
4. Promouvoir (background, 5 à 15 min) :
   ```powershell
   $pw = ConvertTo-SecureString '{{secret:DSRM_PASSWORD}}' -AsPlainText -Force
   Install-ADDSForest -DomainName 'lab.local' -DomainNetbiosName 'LAB' `
       -SafeModeAdministratorPassword $pw -InstallDns -NoRebootOnCompletion -Force
   ```
   `guest_job(job_id, wait_s=900)` jusqu'à `terminé`, code 0.
5. `vm_reset(vm)` puis `guest_ip(vm, wait=true)` (le premier démarrage d'un DC est long).
   Le compte Administrateur local est devenu `LAB\Administrateur` avec le même mot de passe.
6. Vérifier :
   ```powershell
   Get-ADDomain | Select-Object DNSRoot, NetBIOSName, PDCEmulator
   Get-Service NTDS, DNS, Netlogon | Format-Table Name, Status
   dcdiag /q
   ```
7. `snapshot_take(vm, "AD-ok")`.

## Recette : joindre une VM Windows au domaine

Secret requis : `LAB_ADMIN` (mot de passe de `LAB\Administrateur`).
```powershell
$if = (Get-NetAdapter | Where-Object Status -eq 'Up' | Select-Object -First 1).Name
Set-DnsClientServerAddress -InterfaceAlias $if -ServerAddresses 192.168.50.10   # IP du DC
$cred = New-Object PSCredential('LAB\Administrateur', (ConvertTo-SecureString '{{secret:LAB_ADMIN}}' -AsPlainText -Force))
Add-Computer -DomainName 'lab.local' -Credential $cred -Force
```
Puis `vm_reset(vm)`. Vérifier : `(Get-CimInstance Win32_ComputerSystem).Domain`.

## Recettes courantes

- Créer des utilisateurs AD : `New-ADUser -Name 'jdupont' -AccountPassword (ConvertTo-SecureString '{{secret:USER_PW}}' -AsPlainText -Force) -Enabled $true -Path 'CN=Users,DC=lab,DC=local'`
- Rôle Windows : `Install-WindowsFeature <Nom> -IncludeManagementTools` (liste : `Get-WindowsFeature | Where Installed`).
- Mises à jour Linux (Debian) : `echo '{{secret:SUDO_DEBIAN}}' | sudo -S sh -c 'apt-get update && DEBIAN_FRONTEND=noninteractive apt-get -y upgrade'` en background.
- Lab jetable : `snapshot_take` sur la VM modèle, puis `vm_clone(vm, "Nouveau", linked=true, snapshot=…)`.
