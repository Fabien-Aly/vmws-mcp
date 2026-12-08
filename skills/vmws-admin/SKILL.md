---
name: vmws-admin
description: Administrer les VM VMware Workstation Pro (Windows) avec le serveur MCP vmws (créer, démarrer, snapshots, clones, supprimer, démonter un lab, scripts PowerShell/bash dans la VM, rôles Windows, Active Directory, jonction au domaine, paquets Linux, DHCP des VMnet). À utiliser dès qu'on parle de VM, VMware Workstation, lab, AD/contrôleur de domaine dans une VM.
---

# Administrer les VM avec vmws

Outils du serveur MCP `vmws` : `vm_list`, `vm_start`, `vm_stop`, `vm_reset`, `vm_suspend`,
`snapshot_list`, `snapshot_take`, `snapshot_revert`, `snapshot_delete`, `vm_clone`, `vm_delete`, `vm_set_network`, `vm_register`, `guest_ip`,
`guest_tools_state`, `guest_copy_to`, `guest_copy_from`, `vm_screenshot`, `guest_exec`, `guest_job`.

## Mise en place sur un nouveau PC

Prérequis : Windows, VMware Workstation Pro, Python 3.11+ et `uv` (ou `pip`). Rien n'est propre à un PC :
`vmrun.exe` est trouvé par le registre (sinon `VMRUN_PATH`), le dossier des VM est celui des préférences
de Workstation (Édition > Préférences > Espace de travail).

```powershell
git clone <dépôt vmws-mcp> ; cd vmws-mcp
uv venv .venv ; uv pip install -e ".[tools]"
claude mcp add vmws --scope user -- "$PWD\.venv\Scripts\vmws-mcp.exe"
Copy-Item -Recurse skills\vmws-admin "$env:USERPROFILE\.claude\skills\" -Force
```
Puis redémarrer Claude Code. Si les outils `vm_list`… manquent, c'est que le serveur MCP n'est pas branché.

**Trouver le dépôt** (pour les scripts de `tools/`) : `(Get-Command vmws-mcp -ErrorAction SilentlyContinue).Source`,
sinon `claude mcp get vmws` : le chemin de `vmws-mcp.exe` est `<dépôt>\.venv\Scripts\vmws-mcp.exe`. Ne jamais
supposer un chemin : le demander à l'utilisateur si rien ne répond.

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
7. **Suppression = accord explicite, VM par VM.** `vm_delete` est sans retour : nommer à l'utilisateur chaque VM
   (et son dossier) et attendre son « oui » avant l'appel. Ne jamais annoncer « supprimée » sans avoir lu le
   compte-rendu de l'outil.

## Prérequis côté VM

- VMware Tools installés et démarrés (`guest_tools_state` → `running`).
- Un compte invité avec mot de passe, enregistré par l'utilisateur :
  `vmws-mcp set-credential "<VM>" <compte>` (ou `"*"` pour toutes les VM).
- Windows : utiliser le compte **Administrateur intégré** pour les tâches d'administration. Un autre compte
  admin est filtré par l'UAC et les commandes élevées échouent (« accès refusé »).
- Linux : soit le compte `root`, soit `echo '{{secret:SUDO_NOM}}' | sudo -S <commande>`.

## Recette : créer une VM neuve depuis une ISO (installation sans clic)

Aucun outil MCP ne crée de VM : utiliser les scripts de `<dépôt>\tools\` (lancés depuis ce dossier avec
`..\.venv\Scripts\python`). Demander à l'utilisateur où sont ses ISO. Réseau par défaut : NAT (VMnet8) en DHCP.
Les VM produites sont en **français** (fr-FR, clavier AZERTY, fuseau Paris) : pour une autre langue, adapter
les scripts (`new_win11_vm.py` : `fr-FR`, `040c`, `Romance Standard Time` ; `new_debian_vm.py` : `fr_FR`, `fr`,
`latin9`, miroir `ftp.fr.debian.org`) et la carte VNC (`RemoteDisplay.vnc.keyMap`).

1. **Mot de passe court** : demander à l'utilisateur s'il veut choisir le mot de passe. Si oui, il
   l'enregistre AVANT la création, lui-même : `vmws-mcp set-credential "<NOM>" Administrateur` (Windows)
   ou `vmws-mcp set-credential "<NOM>" root` (Debian). Sinon le script en génère un de 8 caractères.
   Jamais de mot de passe dans la conversation. Pour le retrouver, l'utilisateur lance lui-même :
   `python -c "import keyring; print(keyring.get_password('vmws-mcp','<nom en minuscules>|<compte>'))"`.
2. **Windows 11** (nom d'ordinateur = nom de la VM, 15 caractères max) :
   `python new_win11_vm.py <NOM> --iso "<Win11.iso>" --memory 4096 --disk 60 --start`
   → démarre la VM et passe lui-même « Press any key to boot from CD ». Politique de mot de passe simple
   dans la VM (ni complexité, ni longueur minimale, ni expiration). Comptes : `Administrateur`, `vmws`.
2 bis. **Windows Server 2019/2022/2025** : même script, `--server standard|datacenter` (+ `--core` sans interface) :
   `python new_win11_vm.py DC01 --server standard --iso "<Server.iso>" --cpus 2 --memory 4096 --disk 60 --start`.
   L'édition est lue dans le install.wim de l'ISO ; clé générique KMS publique (installe sans activer). ~20 min.
3. **Debian sans bureau** : `python new_debian_vm.py <NOM> --hostname <nom-sans-point> --iso "<netinst.iso>"
   --memory 2048 --disk 20 --start`. Nom d'hôte : lettres, chiffres, tirets (CLONE-13.8 → clone-13-8).
   Comptes : `root`, `vmws` (sudo) ; `--user <nom>` pour un autre compte. Paquets : openssh-server, open-vm-tools,
   sudo (tasksel désactivé). Clavier de la console forcé en AZERTY.
   Options communes : `--dir <dossier parent>` (défaut : dossier des VM de Workstation), `--cpus N`, `--net nat|hostonly|vmnetN` ;
   Debian : `--net2` (2e carte) ; Windows : `--computer-name` (nom ≠ nom de VM).
3 bis. **VM vide qui démarre en PXE** (cible FOG/WDS) : `python new_empty_vm.py <NOM> --os win11|debian --net vmnet1
   --cpus 2 --memory 4096 --disk 50` (UEFI + NVMe + même carte que les masters : e1000e Windows, vmxnet3 Debian).
   VM non inscrite dans la bibliothèque : la démarrer par son chemin (`_vmtools.start_vm`).
   Un serveur DHCP dans une VM (FOG, Windows Server…) impose de couper le DHCP VMware de son réseau : voir
   « Couper le DHCP VMware d'un VMnet ».
4. **Voir l'écran pendant l'installation** (avant les VMware Tools) : le script affiche le port VNC ;
   `python vnc_shot.py <port> <fichier.png>` puis lire l'image.
   **Écran rouge « Échec d'une étape de configuration » (Choisir et installer des logiciels)** : lire la
   cause dans la console des journaux (`python vnc_ctl.py <port> key:alt+F4 wait:1 shot:<png>`). Une
   « Somme de contrôle de hachage incohérente » = paquet abîmé servi par le miroir (vu le 2026-12-07) :
   revenir (`key:alt+F1`), `key:Return` (Continuer) puis `key:Return` sur l'étape surlignée pour la relancer.
   Ne jamais choisir de tâche dans tasksel (c'est ainsi qu'un bureau s'installe).
5. **Attendre la fin** : `guest_tools_state(vm)` = `running` (Windows : 15-25 min ; Debian : 10-15 min).
6. **Vérifier** avec `guest_exec` : nom, IP en DHCP, RAM, disque, Tools ; Debian : `systemctl get-default`
   doit valoir `multi-user.target`, `systemctl is-active ssh` = `active`, aucun paquet `xserver`.
7. **Finir** : `vm_stop(vm)`, puis `python finish_vm.py <NOM>` (débranche les CD, supprime les ISO
   `vmws-*.iso` qui contiennent le mot de passe, retire VNC), puis `vm_start(vm)`, `guest_ip(vm)` et
   `snapshot_take(vm, "installation-propre")`.

## Recette : couper le DHCP VMware d'un VMnet

`python vmnet_dhcp.py status` (sans droits) ; `python vmnet_dhcp.py off vmnet8` / `on vmnet8`. Même effet que la case
« Utiliser le service DHCP local » de l'Éditeur de réseau virtuel (registre `UseDHCP` + `vnetlib -- update dhcp`),
sauvegarde dans `~\.vmws-mcp\backup`. **Ouvre une fenêtre UAC : prévenir l'utilisateur qu'il doit cliquer « Oui »**
(jamais l'agent). Ne couper qu'APRÈS avoir rendu le DHCP de remplacement actif, sinon les VM du réseau perdent leur
adresse. Si plus aucun réseau n'a de DHCP VMware, le service VMnetDHCP s'arrête : c'est normal.
Rappeler à l'utilisateur de le rétablir (`on`) quand le lab est démonté.

## Recette : démarrer une VM UEFI sur le réseau (PXE)

VM éteinte : ajouter `bios.forceSetupOnce = "TRUE"` au .vmx (VM sur le bon réseau, ex. `ethernet0.connectionType =
"custom"` + `ethernet0.vnet = "VMnet1"`), démarrer, puis par VNC descendre sur **EFI Network** (`key:Down` x N, voir
la capture) et `key:Return`. L'option s'efface seule après un démarrage. Frappe VNC (`vnc_ctl.py type:`) : l'invité
doit être en AZERTY, sinon il tape n'importe quoi (a → q). Méthode validée sur un TP FOG complet (Kea, capture, déploiement).

## Recette : lab Active Directory complet (validé le 2026-12-07 : DC01 + client joint, rien à la main)

Paramètres à confirmer : domaine (`lab.local`), NetBIOS (`LAB`), nom et IP fixe du DC (hors plage DHCP).

1. **Créer le serveur** : recette « créer une VM » 2 bis, puis `finish_vm.py` et snapshot `installation-propre`.
2. **Secrets, sans les voir ni les demander** : générer `DSRM_PASSWORD` dans le coffre par un script Python
   (`vault.set_secret`, valeur aléatoire jamais affichée) et copier le mot de passe Administrateur du serveur en
   `LAB_ADMIN` (`vault.set_secret('LAB_ADMIN', vault.get_guest_password('DC01', 'Administrateur'))`).
3. **IP fixe** (le réseau des Tools ne passe pas par l'IP : pas de coupure de `guest_exec`) :
   ```powershell
   $if = (Get-NetAdapter | Where-Object Status -eq 'Up' | Select-Object -First 1).Name
   Set-NetIPInterface -InterfaceAlias $if -Dhcp Disabled
   Get-NetIPAddress -InterfaceAlias $if -AddressFamily IPv4 | Remove-NetIPAddress -Confirm:$false
   Remove-NetRoute -InterfaceAlias $if -DestinationPrefix 0.0.0.0/0 -Confirm:$false -ErrorAction SilentlyContinue
   New-NetIPAddress -InterfaceAlias $if -IPAddress 192.168.64.5 -PrefixLength 24 -DefaultGateway 192.168.64.254
   Set-DnsClientServerAddress -InterfaceAlias $if -ServerAddresses 192.168.64.254
   ```
4. **Rôles** (background) : `Install-WindowsFeature AD-Domain-Services, DHCP -IncludeManagementTools`.
5. **Promotion** (background, ~10 min) :
   ```powershell
   $pw = ConvertTo-SecureString '{{secret:DSRM_PASSWORD}}' -AsPlainText -Force
   Install-ADDSForest -DomainName 'lab.local' -DomainNetbiosName 'LAB' `
       -SafeModeAdministratorPassword $pw -InstallDns -NoRebootOnCompletion -Force
   ```
   **Piège** : `guest_job` peut rester « en cours » alors que la promotion est finie (la session invitée meurt
   avec le compte local). Après ~15 min, ne plus attendre : `vm_reset(vm)`.
6. **Compte** : après promotion, l'Administrateur local n'existe plus ; vmrun exige `LAB\Administrateur`
   (« Invalid user name or password » sinon). Copier le mot de passe dans le coffre sous ce nom
   (`vault.set_guest_password('DC01', r'LAB\Administrateur', …)`), mettre `user = 'LAB\Administrateur'`
   dans `~\.vmws-mcp\config.toml` (chaîne entre apostrophes en TOML) et passer `user=` à `guest_exec`.
7. **SYSVOL** : au premier démarrage, DFSR échoue (événement 1202) et `SysvolReady = 0` : `Get-ADDomain` et
   `nltest /dsgetdc` échouent alors que NTDS/DNS tournent. Corriger : `Restart-Service DFSR -Force`, attendre
   `SysvolReady = 1` (événement 4602, < 1 min). `dcdiag` signale ensuite d'anciens événements : sans gravité.
8. **DNS + DHCP Windows** :
   ```powershell
   Set-DnsServerForwarder -IPAddress 192.168.64.254          # Internet pour les clients
   Add-DhcpServerSecurityGroup
   Add-DhcpServerInDC -DnsName dc01.lab.local -IPAddress 192.168.64.5
   Set-ItemProperty 'HKLM:\SOFTWARE\Microsoft\ServerManager\Roles\12' -Name ConfigurationState -Value 2
   Add-DhcpServerv4Scope -Name 'LAB' -StartRange 192.168.64.10 -EndRange 192.168.64.50 -SubnetMask 255.255.255.0 -State Active
   Set-DhcpServerv4OptionValue -ScopeId 192.168.64.0 -Router 192.168.64.254 -DnsServer 192.168.64.5 -DnsDomain lab.local
   Restart-Service DHCPServer
   ```
9. **Couper le DHCP VMware du réseau** (recette dédiée, UAC cliquée par l'utilisateur).
10. **Joindre un client** : sur le client, `ipconfig /release; ipconfig /renew` (vérifier serveur DHCP = DC,
    DNS = DC), puis
    ```powershell
    $cred = New-Object PSCredential('LAB\Administrateur', (ConvertTo-SecureString '{{secret:LAB_ADMIN}}' -AsPlainText -Force))
    Add-Computer -DomainName 'lab.local' -Credential $cred -Force
    ```
    `vm_reset(vm)` ; vérifier `Test-ComputerSecureChannel` = True et, sur le DC, `Get-ADComputer -Filter *`.
    Le compte local du client (`Administrateur`) reste utilisable par vmrun.

**Variante sans couper le DHCP VMware** (validée le 2026-12-08, DC01 Server 2025 + DEB01 Debian 13) : sauter les
étapes 8 (DHCP Windows) et 9, garder le DHCP VMware et faire pointer le DNS des clients vers le DC
(Windows : `Set-DnsClientServerAddress … -ServerAddresses 192.168.64.5`). Seul `Set-DnsServerForwarder` reste utile.

## Recette : joindre une Debian au domaine (realmd + sssd, validé le 2026-12-08)

Prérequis : domaine prêt (recette AD), secret `LAB_ADMIN`, heure à l'heure (VMware Tools : écart de quelques secondes).
Compte invité : `root`. Snapshot avant (règle 1).

1. **Paquets** (background) :
   `DEBIAN_FRONTEND=noninteractive apt-get install -y realmd sssd sssd-tools libnss-sss libpam-sss adcli samba-common-bin krb5-user oddjob oddjob-mkhomedir packagekit`
2. **DNS vers le DC, IP toujours en DHCP** (Debian 13 = ifupdown + dhcpcd) : ajouter à `/etc/dhcpcd.conf`
   `static domain_name_servers=192.168.64.5`, `static domain_search=lab.local`, `static domain_name=lab.local`, puis
   `ifdown ens160; ifup ens160` (le réseau des Tools ne passe pas par l'IP : pas de coupure de `guest_exec`).
   **Piège** : `dhcpcd -n` (HUP) arrête dhcpcd et vide `resolv.conf`. Vérifier `getent hosts dc01.lab.local`
   et `realm discover lab.local`.
3. **Nom complet** : `/etc/hosts` → `127.0.1.1	deb01.lab.local deb01` (sinon `deb01.localdomain`).
4. **Jonction** : `printf '%s' '{{secret:LAB_ADMIN}}' | realm join -v --membership-software=samba --client-software=sssd --user=Administrateur lab.local`
   **Piège Windows Server 2025** : la jonction par défaut (adcli) crée le compte ordinateur puis échoue sur
   « Couldn't set password for computer account: Message stream modified » (incompatibilité connue, fiche Red Hat
   7100465). `--membership-software=samba` (`net ads join`) passe sans toucher à la sécurité du DC. Après un échec,
   supprimer le compte à moitié créé sur le DC (`Get-ADComputer DEB01 | Remove-ADObject -Recursive -Confirm:$false`).
5. **Dossier personnel** : `pam-auth-update --enable mkhomedir`.
6. **Vérifier** : `realm list` (`configured: kerberos-member`), `id administrateur@lab.local` (groupes AD),
   `su - administrateur@lab.local -c whoami` (crée `/home/administrateur@lab.local`) ; sur le DC
   `Get-ADComputer DEB01` et `Resolve-DnsName deb01.lab.local`. Les noms sont au format `nom@lab.local`.

## Recette : changer le réseau d'une VM (validé le 2026-12-08)

1. `vm_stop(vm)` (le .vmx n'est pas modifiable VM allumée), attendre qu'elle soit éteinte (`vm_list`).
2. `vm_set_network(vm, "nat" | "bridged" | "hostonly" | "VMnetN", adapter=0)`. VMnet0/1/8 sont enregistrés
   sous leur nom standard (bridged/hostonly/nat). La carte doit exister (sinon l'ajouter dans Workstation).
3. `vm_start(vm)`, puis `guest_ip(vm)` : l'adresse change de sous-réseau (DHCP du VMnet visé). Une VM en IP fixe
   (contrôleur de domaine) garde son adresse : la changer dans la VM si le sous-réseau change.
4. Workstation réécrit le .vmx au démarrage mais garde le nouveau réseau ; rien à faire dans son interface.

## Recette : inscrire une VM créée par script dans la bibliothèque

Une VM démarrée avec `vm_start(gui=true)` s'y inscrit seule. Sinon (créée sans `--start`, copiée d'ailleurs) :
`vm_register(vm)`. Il ouvre la VM dans Workstation (qui se lance s'il est fermé), sans la démarrer, et
Workstation l'ajoute lui-même à sa bibliothèque. L'onglet ouvert verrouille la VM (dossier `.vmx.lck`) et vmrun
refuse alors de la supprimer (« Autorisations insuffisantes ») : `vm_delete` ferme lui-même cet onglet
(UI Automation + clic envoyé par message Windows, sans souris ni clavier) ; un verrou périmé (processus mort)
ne bloque rien. Le serveur voit déjà ces VM : il lit aussi le dossier des VM
de Workstation (Préférences > Espace de travail).

## Recette : supprimer une VM / démonter un lab (validé le 2026-12-08)

1. **Inventaire du lab** : lister ce qu'il a créé (VM, clones liés, secrets `{{secret:…}}`, réseaux dont le DHCP VMware
   est coupé, sections de `config.toml`) et le faire valider par l'utilisateur (règle 7).
2. **Disque présent ?** `vm_list` : une VM « introuvable » = disque débranché ou dossier déplacé. S'arrêter et le
   dire ; ne rien supprimer à moitié. Prévenir l'utilisateur de ne pas débrancher un disque externe pendant
   l'opération (un exFAT coupé en pleine écriture finit en « Full Repair Needed »).
3. **Éteindre** chaque VM (`vm_stop`, `hard=true` si l'invité ne répond pas). Workstation peut rester ouvert :
   `vm_delete` ferme l'onglet de la VM s'il la verrouille, et si Workstation est ouvert il note la VM pour la retirer
   de la bibliothèque au premier appel d'un outil vmws après sa fermeture (`~/.vmws-mcp/bibliotheque-a-nettoyer.txt`).
4. **Supprimer** : clones liés d'abord (l'outil refuse le parent tant qu'un clone en dépend ; vmrun, lui, le
   laisserait faire et casserait le clone), puis `vm_delete(vm, confirm="<nom exact>")`. Lire le compte-rendu :
   « Restent dans le dossier » = fichiers non supprimés à signaler (ne pas les effacer sans accord).
   L'outil efface aussi les mots de passe propres à la VM (pas ceux enregistrés pour `"*"`) et sa section de config.
5. **Réseau** : `python vmnet_dhcp.py on vmnetN` pour chaque réseau dont le DHCP VMware avait été coupé (UAC).
6. **Secrets du lab** : `vmws-mcp delete-secret <NOM>` (n'affiche rien ; ex. `DSRM_PASSWORD`, `LAB_ADMIN`).
7. **Vérifier** : `vm_list` ne montre plus les VM, `vmnet_dhcp.py status` montre le DHCP rétabli.

Une VM créée par script et jamais ouverte dans Workstation est connue de `vm_list` si elle est dans `clone_dir` ou
dans le dossier des VM de Workstation (Préférences > Espace de travail).
Si un disque a été débranché pendant une suppression : l'utilisateur lance `chkdsk X: /f` (console administrateur),
puis on reprend à l'étape 2 ; les dossiers `X:\FOUND.nnn` créés par chkdsk sont à lui (supprimer seulement sur accord).

## Recettes courantes

- Créer des utilisateurs AD : `New-ADUser -Name 'jdupont' -AccountPassword (ConvertTo-SecureString '{{secret:USER_PW}}' -AsPlainText -Force) -Enabled $true -Path 'CN=Users,DC=lab,DC=local'`
- Rôle Windows : `Install-WindowsFeature <Nom> -IncludeManagementTools` (liste : `Get-WindowsFeature | Where Installed`).
- Mises à jour Linux (Debian) : `echo '{{secret:SUDO_DEBIAN}}' | sudo -S sh -c 'apt-get update && DEBIAN_FRONTEND=noninteractive apt-get -y upgrade'` en background.
- Lab jetable : `snapshot_take` sur la VM modèle, puis `vm_clone(vm, "Nouveau", linked=true, snapshot=…)`.
