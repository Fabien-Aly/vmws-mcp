---
name: vmws-admin
description: Administrer les VM VMware Workstation Pro (Windows) avec le serveur MCP vmws (créer, démarrer, snapshots, clones, supprimer, démonter un lab, scripts PowerShell/bash dans la VM, rôles Windows, Active Directory, jonction au domaine, paquets Linux, DHCP des VMnet). À utiliser dès qu'on parle de VM, VMware Workstation, lab, AD/contrôleur de domaine dans une VM.
---

# Administrer les VM avec vmws

Outils du serveur MCP `vmws` : `vm_list`, `vm_start`, `vm_stop`, `vm_reset`, `vm_suspend`,
`snapshot_list`, `snapshot_take`, `snapshot_revert`, `snapshot_delete`, `vm_clone`, `vm_delete`, `vm_info`,
`vm_configure`, `vm_set_network`, `vm_register`, `guest_ip`, `guest_tools_state`, `guest_copy_to`, `guest_copy_from`, `vm_screenshot`, `guest_exec`,
`guest_job`.

## Recettes détaillées (lire seulement celle dont on a besoin)

| Besoin | Fichier |
|---|---|
| Créer une VM neuve depuis une ISO (Windows 11, Windows Server, Debian, VM vide PXE), démarrer en PXE | [recettes/creer-vm.md](recettes/creer-vm.md) |
| Lab Active Directory (contrôleur de domaine, DNS, DHCP, client Windows joint) | [recettes/lab-ad.md](recettes/lab-ad.md) |
| Joindre une Debian au domaine (realmd + sssd) | [recettes/debian-ad.md](recettes/debian-ad.md) |
| Supprimer une VM, démonter un lab | [recettes/demonter-lab.md](recettes/demonter-lab.md) |

Les recettes courtes (réseau d'une VM, bibliothèque, DHCP VMware) sont plus bas dans ce fichier.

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
Puis redémarrer Claude Code (aussi après chaque mise à jour du serveur : il n'est chargé qu'au démarrage).
Si les outils `vm_list`… manquent, c'est que le serveur MCP n'est pas branché.

**Trouver le dépôt** (pour les scripts de `tools/`) : `(Get-Command vmws-mcp -ErrorAction SilentlyContinue).Source`,
sinon `claude mcp get vmws` : le chemin de `vmws-mcp.exe` est `<dépôt>\.venv\Scripts\vmws-mcp.exe`. Ne jamais
supposer un chemin : le demander à l'utilisateur si rien ne répond.

## Règles

1. **Snapshot d'abord.** Avant toute modification d'une VM (rôle, domaine, mise à jour) :
   `snapshot_take(vm, "avant-<action>-<date>")`. En cas d'échec, proposer `snapshot_revert` à l'utilisateur.
   Un seul snapshot par étape risquée : pas de snapshots en série « au cas où ».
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
8. **Aucune adresse supposée.** Le sous-réseau des VMnet change d'un PC à l'autre : le lire
   (`python vmnet_dhcp.py status vmnet8`) et lire la passerelle dans la VM (bail DHCP en cours) avant d'écrire
   une IP fixe, un redirecteur DNS ou une étendue DHCP. Les adresses des recettes ne sont que des exemples.

## Prérequis côté VM

- VMware Tools installés et démarrés (`guest_tools_state` → `running`).
- Un compte invité avec mot de passe, enregistré par l'utilisateur :
  `vmws-mcp set-credential "<VM>" <compte>` (ou `"*"` pour toutes les VM).
- Windows : utiliser le compte **Administrateur intégré** pour les tâches d'administration. Un autre compte
  admin est filtré par l'UAC et les commandes élevées échouent (« accès refusé »).
- Linux : soit le compte `root`, soit `echo '{{secret:SUDO_NOM}}' | sudo -S <commande>`.
- **VM chiffrée** (colonne « chiffrée » de `vm_list`, souvent un Windows 11 avec vTPM) : vmrun exige son mot de
  passe de chiffrement. Le serveur prend tout seul celui que Workstation a rangé dans le Gestionnaire
  d'identification Windows à la création de la VM. S'il n'y est pas, l'outil renvoie la commande à transmettre
  à l'utilisateur : `vmws-mcp set-vm-password "<VM>"` (il le saisit lui-même, jamais dans la conversation).

## Recette : changer le réseau d'une VM (validé le 2026-12-08)

1. `vm_stop(vm)` (le .vmx n'est pas modifiable VM allumée), attendre qu'elle soit éteinte (`vm_list`).
2. `vm_set_network(vm, "nat" | "bridged" | "hostonly" | "VMnetN", adapter=0)`. VMnet0/1/8 sont enregistrés
   sous leur nom standard (bridged/hostonly/nat). La carte doit exister (`vm_info` les liste ;
   sinon `vm_configure(vm, add_network=…)` en ajoute une, déjà branchée sur le réseau voulu).
3. `vm_start(vm)`, puis `guest_ip(vm)` : l'adresse change de sous-réseau (DHCP du VMnet visé). Une VM en IP fixe
   (contrôleur de domaine) garde son adresse : la changer dans la VM si le sous-réseau change.
4. Workstation réécrit le .vmx au démarrage mais garde le nouveau réseau ; rien à faire dans son interface.

## Recette : voir ou changer le matériel d'une VM (validé le 2026-12-09)

1. `vm_info(vm)` : mémoire, processeurs, cartes réseau (réseau, modèle, MAC), disques (emplacement, taille),
   lecteurs CD, micrologiciel, TPM. Toujours le lire avant de modifier.
2. `vm_stop(vm)`, puis `vm_configure(vm, memory_mb=4096, cpus=2, add_network="VMnet2", add_disk_gb=20)` (un ou
   plusieurs paramètres). Mémoire en multiple de 4, plafonnée à la RAM de l'hôte ; processeurs sur un seul socket.
   La carte ajoutée reprend le modèle de la première ; le disque neuf (extensible) va sur le contrôleur du premier.
3. `vm_start(vm)`. Un disque ajouté est vide : le partitionner et le formater dans la VM (`guest_exec`). Une
   nouvelle carte réseau Debian n'est pas configurée d'office : l'ajouter à `/etc/network/interfaces` si besoin.
4. **Retirer** : `vm_configure(vm, remove_network=1)` (numéro de carte, voir `vm_info`) et/ou
   `vm_configure(vm, remove_disk="nvme0:1")` (emplacement). Le disque de démarrage est refusé. Un disque retiré est
   seulement débranché : son fichier `.vmdk` reste dans le dossier de la VM ; le dire à l'utilisateur et ne
   l'effacer qu'avec son accord (règle 7). Avant de retirer un disque, vérifier dans la VM qu'il n'est plus utilisé
   (fstab Linux, lettre de lecteur Windows), sinon la VM peut ne plus démarrer.
5. VM chiffrée : sa configuration est dans un bloc chiffré du .vmx, illisible par l'outil ; la modifier dans
   Workstation (Paramètres de la VM).

## Recette : inscrire une VM dans la bibliothèque de Workstation

Le serveur voit déjà les VM du dossier des VM de Workstation et de `clone_dir`, inscrites ou non : l'inscription
ne sert qu'à les voir dans l'interface de Workstation. Une VM démarrée avec `vm_start(gui=true)` s'inscrit seule.
Sinon (créée sans `--start`, copiée d'ailleurs) : `vm_register(vm)`. Il ouvre la VM dans un onglet de Workstation
(qui se lance s'il est fermé), sans la démarrer. Cet onglet verrouille la VM (dossier `.vmx.lck`) ; `vm_delete`
le ferme lui-même au besoin.

## Recette : couper le DHCP VMware d'un VMnet

`python vmnet_dhcp.py status` (sans droits) ; `python vmnet_dhcp.py off vmnet8` / `on vmnet8`. Même effet que la case
« Utiliser le service DHCP local » de l'Éditeur de réseau virtuel (registre `UseDHCP` + `vnetlib -- update dhcp`),
sauvegarde dans `~\.vmws-mcp\backup`. **Ouvre une fenêtre UAC : prévenir l'utilisateur qu'il doit cliquer « Oui »**
(jamais l'agent). Ne couper qu'APRÈS avoir rendu le DHCP de remplacement actif, sinon les VM du réseau perdent leur
adresse. Si plus aucun réseau n'a de DHCP VMware, le service VMnetDHCP s'arrête : c'est normal.
Rappeler à l'utilisateur de le rétablir (`on`) quand le lab est démonté.

## Recettes courantes

- Créer des utilisateurs AD : `New-ADUser -Name 'jdupont' -AccountPassword (ConvertTo-SecureString '{{secret:USER_PW}}' -AsPlainText -Force) -Enabled $true -Path 'CN=Users,DC=lab,DC=local'`
- Rôle Windows : `Install-WindowsFeature <Nom> -IncludeManagementTools` (liste : `Get-WindowsFeature | Where Installed`).
- Mises à jour Linux (Debian) : `echo '{{secret:SUDO_DEBIAN}}' | sudo -S sh -c 'apt-get update && DEBIAN_FRONTEND=noninteractive apt-get -y upgrade'` en background.
- Lab jetable : `snapshot_take` sur la VM modèle, puis `vm_clone(vm, "Nouveau", linked=true, snapshot=…)`.

## Erreurs fréquentes

| Message | Cause | Que faire |
|---|---|---|
| « Invalid user name or password » | Compte invité faux ou disparu (après promotion AD, l'Administrateur local n'existe plus) | Domaine : `LAB\Administrateur` (voir `recettes/lab-ad.md`, étape 6) ; sinon l'utilisateur relance `vmws-mcp set-credential` |
| « Autorisations insuffisantes » / « Insufficient permissions » | VM ouverte dans un onglet de Workstation (verrou `.vmx.lck`) | `vm_delete` ferme l'onglet seul ; pour une autre opération, l'onglet doit être fermé |
| « The VMware Tools are not running » ou outil invité qui attend | Tools pas encore démarrés (installation, démarrage) ou absents | `guest_ip(vm, wait=true)`, sinon `vm_screenshot` ; installation : voir l'écran par VNC |
| « La VM … est chiffrée » | Mot de passe de chiffrement introuvable | Transmettre `vmws-mcp set-vm-password "<VM>"` à l'utilisateur |
| « … est chiffrée : sa configuration est dans un bloc chiffré » | `vm_configure` / `vm_set_network` sur une VM chiffrée | La modifier dans Workstation (Paramètres de la VM) |
| VM « introuvable » dans `vm_list` | Disque externe débranché ou dossier déplacé | Le dire et s'arrêter ; ne rien supprimer à moitié |
| Outil inconnu (`vm_set_network`…) | Serveur MCP chargé avant sa mise à jour | Redémarrer Claude Code |
| `guest_job` reste « en cours » après un redémarrage | La session invitée est morte avec le redémarrage ou le compte | Vérifier l'état réel dans la VM ; après un délai raisonnable, `vm_reset` |
