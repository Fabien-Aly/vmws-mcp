# Recette : lab Active Directory complet (validé le 2026-12-07 : DC01 + client joint, rien à la main)

Paramètres à confirmer avec l'utilisateur : domaine (`lab.local`), NetBIOS (`LAB`), nom du DC (`DC01`).
Les adresses ci-dessous sont des **variables** à remplir à l'étape 0, jamais à recopier : le sous-réseau du NAT
VMware change d'un PC à l'autre.

| Variable | Exemple | Où la lire |
|---|---|---|
| `<RESEAU>` | `192.168.64.0` | `python vmnet_dhcp.py status vmnet8` (ou le VMnet du lab) |
| `<PREFIXE>` / `<MASQUE>` | `24` / `255.255.255.0` | dans la VM, bail DHCP en cours (étape 0) |
| `<PLAGE_VMWARE>` | `.10-.50` | même commande : plage du DHCP VMware |
| `<PASSERELLE>` | `192.168.64.254` | dans la VM, bail DHCP en cours (étape 0) ; par défaut VMware : `.2` |
| `<DNS_AMONT>` | `192.168.64.254` | dans la VM, DNS du bail DHCP en cours (le relais DNS du NAT VMware) |
| `<IP_DC>` | `192.168.64.5` | à choisir : dans `<RESEAU>`, hors `<PLAGE_VMWARE>`, ni `.1` (hôte), ni la passerelle |

0. **Lire le réseau** : sur l'hôte `python vmnet_dhcp.py status vmnet8`, puis dans le serveur (encore en DHCP) :
   ```powershell
   $c = Get-NetIPConfiguration | Where-Object IPv4DefaultGateway | Select-Object -First 1
   "$($c.InterfaceAlias) | IP $($c.IPv4Address.IPAddress)/$($c.IPv4Address.PrefixLength) | passerelle $($c.IPv4DefaultGateway.NextHop) | DNS $($c.DNSServer.ServerAddresses -join ',')"
   ```
   Choisir `<IP_DC>` et l'annoncer à l'utilisateur avant de l'appliquer.
1. **Créer le serveur** : `creer-vm.md` (Windows Server), puis `finish_vm.py` et snapshot `installation-propre`.
2. **Secrets, sans les voir ni les demander** : générer `DSRM_PASSWORD` dans le coffre par un script Python
   (`vault.set_secret`, valeur aléatoire jamais affichée) et copier le mot de passe Administrateur du serveur en
   `LAB_ADMIN` (`vault.set_secret('LAB_ADMIN', vault.get_guest_password('DC01', 'Administrateur'))`).
3. **IP fixe** (le réseau des Tools ne passe pas par l'IP : pas de coupure de `guest_exec`) :
   ```powershell
   $if = (Get-NetIPConfiguration | Where-Object IPv4DefaultGateway | Select-Object -First 1).InterfaceAlias
   Set-NetIPInterface -InterfaceAlias $if -Dhcp Disabled
   Get-NetIPAddress -InterfaceAlias $if -AddressFamily IPv4 | Remove-NetIPAddress -Confirm:$false
   Remove-NetRoute -InterfaceAlias $if -DestinationPrefix 0.0.0.0/0 -Confirm:$false -ErrorAction SilentlyContinue
   New-NetIPAddress -InterfaceAlias $if -IPAddress <IP_DC> -PrefixLength <PREFIXE> -DefaultGateway <PASSERELLE>
   Set-DnsClientServerAddress -InterfaceAlias $if -ServerAddresses <DNS_AMONT>
   ```
4. **Rôles** (background) : `Install-WindowsFeature AD-Domain-Services, DHCP -IncludeManagementTools`
   (`DHCP` inutile dans la variante sans DHCP Windows, plus bas).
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
8. **DNS + DHCP Windows** (choisir une étendue dans `<RESEAU>` qui ne contient pas `<IP_DC>`) :
   ```powershell
   Set-DnsServerForwarder -IPAddress <DNS_AMONT>          # Internet pour les clients
   Add-DhcpServerSecurityGroup
   Add-DhcpServerInDC -DnsName dc01.lab.local -IPAddress <IP_DC>
   Set-ItemProperty 'HKLM:\SOFTWARE\Microsoft\ServerManager\Roles\12' -Name ConfigurationState -Value 2
   Add-DhcpServerv4Scope -Name 'LAB' -StartRange <DEBUT_ETENDUE> -EndRange <FIN_ETENDUE> -SubnetMask <MASQUE> -State Active
   Set-DhcpServerv4OptionValue -ScopeId <RESEAU> -Router <PASSERELLE> -DnsServer <IP_DC> -DnsDomain lab.local
   Restart-Service DHCPServer
   ```
9. **Couper le DHCP VMware du réseau** (recette de SKILL.md, UAC cliquée par l'utilisateur).
10. **Joindre un client** : sur le client, `ipconfig /release; ipconfig /renew` (vérifier serveur DHCP = DC,
    DNS = DC), puis
    ```powershell
    $cred = New-Object PSCredential('LAB\Administrateur', (ConvertTo-SecureString '{{secret:LAB_ADMIN}}' -AsPlainText -Force))
    Add-Computer -DomainName 'lab.local' -Credential $cred -Force
    ```
    `vm_reset(vm)` ; vérifier `Test-ComputerSecureChannel` = True et, sur le DC, `Get-ADComputer -Filter *`.
    Le compte local du client (`Administrateur`) reste utilisable par vmrun.

**Variante sans couper le DHCP VMware** (validée le 2026-12-08, DC01 Server 2025 + DEB01 Debian 13) : sauter les
étapes 8 (sauf `Set-DnsServerForwarder`) et 9, garder le DHCP VMware et faire pointer le DNS des clients vers le DC
(Windows : `Set-DnsClientServerAddress -InterfaceAlias <carte> -ServerAddresses <IP_DC>` ; Debian : `debian-ad.md`).
