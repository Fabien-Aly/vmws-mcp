# vmws-mcp

[![English](https://img.shields.io/badge/lang-English-lightgrey)](README.md) [![Français](https://img.shields.io/badge/lang-Fran%C3%A7ais-blue)](README.fr.md)

Serveur MCP minimal et prudent pour **VMware Workstation Pro** sous Windows, basé sur `vmrun`
(aucun service vmrest à lancer), pensé pour qu'un agent IA administre des VM sans jamais voir un mot de passe.

## Outils (17)

| # | Outil | Rôle | Risque |
|---|---|---|---|
| 1 | `vm_list` | VM connues, état, système, protection | lecture |
| 2 | `vm_start` | démarrer (gui ou non) | modif |
| 3 | `vm_stop` | arrêter (soft / hard) | **destructif** |
| 4 | `vm_reset` | redémarrer (soft / hard) | **destructif** |
| 5 | `vm_suspend` | mettre en veille | modif |
| 6 | `snapshot_list` | arbre des snapshots | lecture |
| 7 | `snapshot_take` | prendre un snapshot | modif |
| 8 | `snapshot_revert` | revenir à un snapshot (refusé si VM protégée) | **destructif** |
| 9 | `snapshot_delete` | supprimer un snapshot (refusé si VM protégée) | **destructif** |
| 10 | `vm_clone` | clone complet ou lié, dans `clone_dir` | modif |
| 11 | `guest_ip` | IP de l'invité, attend les VMware Tools | lecture |
| 12 | `guest_tools_state` | état des VMware Tools | lecture |
| 13 | `guest_copy_to` | dossier d'échange → invité | modif |
| 14 | `guest_copy_from` | invité → dossier d'échange | modif |
| 15 | `vm_screenshot` | capture d'écran (image renvoyée à l'agent) | lecture |
| + | `guest_exec` | script PowerShell (Windows) ou bash (Linux) dans la VM, avec sortie et code de retour | **destructif** |
| + | `guest_job` | suivre une tâche longue lancée en arrière-plan | lecture |

Pas de suppression de VM, pas de dossiers partagés, pas de redirection de ports : volontairement absents.

## Garde-fous

- **VM désignées par leur nom** : seules les VM de l'inventaire Workstation et de `clone_dir` sont accessibles,
  jamais un chemin `.vmx` arbitraire.
- **Fichiers de l'hôte** : uniquement dans le dossier d'échange (`exchange_dir`), chemins relatifs, sans `..`.
- **Mots de passe** : dans le Gestionnaire d'identification Windows, saisis par l'utilisateur (`set-credential`,
  `set-secret`), jamais par l'agent. Les scripts utilisent `{{secret:NOM}}` ; toute sortie est masquée (`***`).
  Le script envoyé dans la VM s'efface dès qu'il a tourné, et sa copie locale aussitôt après l'envoi.
- **vmrun sans shell** : liste d'arguments, valeurs commençant par `-` refusées, délais bornés.
- **VM protégées** (`protected = true`) : retour ou suppression de snapshot refusés.
- **VM chiffrées** (souvent les Windows 11 avec vTPM) : le mot de passe que Workstation a rangé lui-même dans le
  Gestionnaire d'identification (`VMware Encrypted VM: <vmx>`) est utilisé automatiquement ; sinon `vmws-mcp set-vm-password`.
- Limite connue : `vmrun` reçoit le mot de passe invité en argument (`-gp`), donc visible des autres
  programmes de l'hôte pendant l'appel. C'est une contrainte de vmrun lui-même.

## Prérequis

- Windows 10/11 avec **VMware Workstation Pro** 17 ou plus récent (testé sur 26.0.1), sans service vmrest.
- Python 3.11+ et [uv](https://docs.astral.sh/uv/) (ou pip).
- Dans chaque VM : VMware Tools installés et un compte invité avec mot de passe
  (sous Windows, le compte **Administrateur intégré**, qui n'est pas filtré par l'UAC).

## Installation

```powershell
git clone https://github.com/Fabien-Aly/vmws-mcp
cd vmws-mcp
uv venv .venv
uv pip install -e ".[dev]"
```

Enregistrer les mots de passe invités (saisie masquée) :

```powershell
.venv\Scripts\vmws-mcp set-credential "MaVM" Administrateur
.venv\Scripts\vmws-mcp set-credential "*" Administrateur    # valable pour toutes les VM
.venv\Scripts\vmws-mcp set-vm-password "MaVM"              # seulement pour une VM chiffrée
.venv\Scripts\vmws-mcp set-secret DSRM_PASSWORD            # utilisable dans les scripts : {{secret:DSRM_PASSWORD}}
```

Configuration facultative `%USERPROFILE%\.vmws-mcp\config.toml` :

```toml
exchange_dir = "C:/Users/<toi>/vmws-exchange"
clone_dir = "C:/Users/<toi>/Documents/Virtual Machines"

[vms."MaVM"]
user = "Administrateur"

[vms."DC01"]
user = "Administrateur"
protected = true
```

Brancher sur Claude Code :

```powershell
claude mcp add vmws --scope user -- "<chemin du clone>\.venv\Scripts\vmws-mcp.exe"
```

Le skill `skills/vmws-admin/SKILL.md` (règles et recettes AD, jonction au domaine, Linux) se copie dans
`%USERPROFILE%\.claude\skills\vmws-admin\`.

## Créer une VM Windows 11 de lab (sans clic)

`tools/new_win11_vm.py` prépare une VM Windows 11 fr-FR à installation automatique : contournement TPM / Secure Boot
(une vTPM imposerait le chiffrement de la VM, impossible à créer en ligne de commande), compte Administrateur activé,
VMware Tools installés à la première ouverture de session, mot de passe aléatoire rangé directement dans le coffre.

```powershell
uv pip install -e ".[tools]"
.venv\Scripts\python tools\new_win11_vm.py W11-LAB --iso C:\ISO\Win11_fr-fr.iso
```

Puis : démarrer la VM, lancer `tools\vnc_space.py 5971 25` (appuie sur Espace au « Press any key to boot from CD »),
attendre `guest_tools_state` = `running`, et **retirer du .vmx l'accès VNC et l'ISO `vmws-unattend.iso`**
(elle contient le mot de passe). `tools\vnc_ctl.py` et `tools\vnc_shot.py` permettent de piloter / voir la VM par VNC
avant l'installation des Tools.

## Pièges connus

- Le CD des VMware Tools de Workstation 26 contient `setup.exe` (plus de `setup64.exe`).
- VM chiffrées : vmrun exige `-vp`. Workstation range ce mot de passe en octets UTF-8, que `keyring` lit comme de
  l'UTF-16 : vmws le redécode.
- `captureScreen` et toutes les opérations invitées exigent des VMware Tools en marche.
- VNC de VMware avec un invité AZERTY : `RemoteDisplay.vnc.keyMap = "fr"` ne suffit pas, les chiffres et `/ . + > ? %`
  doivent être envoyés avec Maj (géré par `vnc_ctl.py`).
- Un mot de passe invité très court est masqué partout où il apparaît dans les sorties (`***`).

## Tests

```powershell
.venv\Scripts\python -m pytest          # sans VM, vmrun simulé
.venv\Scripts\python -m pytest -m live  # sur une vraie VM
```

## Licence

MIT
