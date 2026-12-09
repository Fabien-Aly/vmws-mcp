"""Serveur MCP vmws : 20 commandes vmrun + exécution de scripts dans la VM (guest_exec / guest_job)."""

from __future__ import annotations

import asyncio
import ctypes
import functools
import os
import re
import subprocess
import time
from functools import lru_cache
from pathlib import Path

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import vault
from .config import Config, config_path, load_config, remove_vm_section
from .guest import GuestRunner, Job
from .inventory import (VM, configure, forget, hardware, known_vms, linked_clones, next_disk_slot, read_inventory,
                        resolve, set_network)
from .vault import get_guest_password, get_vm_password
from .vmrun import VMRun, VmrunError, check_arg

INSTRUCTIONS = """Pilote les VM VMware Workstation Pro de cet ordinateur.
- Désigne une VM par son nom affiché (voir vm_list).
- Avant une modification importante dans une VM, prends un snapshot (snapshot_take).
- Pour administrer une VM (rôles Windows, AD, paquets Linux…), utilise guest_exec avec un script
  PowerShell (VM Windows) ou bash (VM Linux). Une tâche de plus de quelques minutes : background=true,
  puis guest_job(job_id, wait_s=…) pour la suivre.
- Ne mets jamais de mot de passe en clair dans un script : écris {{secret:NOM}} ; l'utilisateur
  enregistre la valeur avec `vmws-mcp set-secret NOM`. Les mots de passe invités sont déjà enregistrés.
- Les fichiers de l'hôte ne s'échangent que via le dossier d'échange (chemins relatifs à ce dossier).
- vm_delete efface une VM sans retour possible : seulement après l'accord explicite de l'utilisateur pour cette VM.
"""

mcp = MCPServer("vmws", instructions=INSTRUCTIONS)

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
CHANGE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
DANGER = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)
VM_NAME = re.compile(r"^[\w][\w .()-]{0,63}$")


def tool(annotations: ToolAnnotations):
    """Enregistre un outil ; nos erreurs prévues remontent telles quelles à l'agent (ToolError)."""
    def deco(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            try:
                return await fn(*args, **kwargs)
            except (ValueError, PermissionError, FileExistsError, FileNotFoundError, VmrunError, RuntimeError) as e:
                raise ToolError(str(e)) from e
            except asyncio.TimeoutError as e:
                raise ToolError("Délai dépassé : vmrun ne répond pas (VM bloquée ?)") from e
        return mcp.tool(annotations=annotations)(wrapper)
    return deco


@lru_cache(maxsize=1)
def _vmrun() -> VMRun:
    return VMRun()


def _ctx(vm_name: str) -> tuple[Config, VM]:
    _flush_pending_forget()
    cfg = load_config()
    return cfg, resolve(cfg, vm_name)


def _creds(cfg: Config, vm: VM, user: str | None) -> tuple[str, str]:
    user = user or cfg.vm(vm.name).user
    if not user:
        raise ValueError(
            f"Compte invité inconnu pour « {vm.name} » : passe user=… ou ajoute user dans config.toml"
        )
    return user, get_guest_password(vm.name, user)


def _vp(vm: VM) -> str | None:
    """Mot de passe de chiffrement de la VM (option -vp de vmrun), si elle est chiffrée."""
    return get_vm_password(vm.name, str(vm.vmx)) if vm.encrypted else None


def _try_creds(cfg: Config, vm: VM, user: str | None) -> tuple[str | None, str | None]:
    try:
        return _creds(cfg, vm, user)
    except ValueError:
        return None, None


def _exchange_path(cfg: Config, local: str) -> Path:
    p = (cfg.exchange_dir / local).resolve()
    if not p.is_relative_to(cfg.exchange_dir) or p.is_relative_to(cfg.jobs_dir) or p == cfg.exchange_dir:
        raise ValueError(f"Chemin hors du dossier d'échange ({cfg.exchange_dir}) : {local}")
    return p


def _guard_protected(cfg: Config, vm: VM, action: str) -> None:
    if cfg.vm(vm.name).protected:
        raise PermissionError(f"« {vm.name} » est protégée (config.toml) : {action} refusé")


async def _plain(command: str, vm_name: str, *args: str, timeout: float = 300) -> str:
    _, vm = _ctx(vm_name)
    r = await _vmrun().run(command, str(vm.vmx), *args, timeout=timeout, vm_password=_vp(vm))
    return r.output or "OK"


# ─────────────────────────── 1-5 : inventaire et alimentation ───────────────────────────

@tool(READ)
async def vm_list() -> str:
    """Liste les VM connues (inventaire Workstation + dossier des clones) avec leur état."""
    _flush_pending_forget()
    cfg = load_config()
    running = (await _vmrun().run("list")).output.splitlines()[1:]
    running_set = {r.strip().casefold() for r in running}
    lines = ["nom | état | système | protégée | chiffrée | fichier"]
    for vm in sorted(known_vms(cfg), key=lambda v: v.name.casefold()):
        state = "allumée" if str(vm.vmx).casefold() in running_set else (
            "éteinte" if vm.vmx.is_file() else "introuvable")
        prot = "oui" if cfg.vm(vm.name).protected else "non"
        enc = "oui" if vm.vmx.is_file() and vm.encrypted else "non"
        lines.append(f"{vm.name} | {state} | {vm.guest_os or '?'} | {prot} | {enc} | {vm.vmx}")
    return "\n".join(lines)


@tool(CHANGE)
async def vm_start(vm: str, gui: bool = True) -> str:
    """Démarre une VM (gui=true : visible dans Workstation)."""
    return await _plain("start", vm, "gui" if gui else "nogui")


@tool(DANGER)
async def vm_stop(vm: str, hard: bool = False) -> str:
    """Arrête une VM. hard=true coupe l'alimentation (risque de perte de données)."""
    return await _plain("stop", vm, "hard" if hard else "soft")


@tool(DANGER)
async def vm_reset(vm: str, hard: bool = False) -> str:
    """Redémarre une VM (soft = redémarrage propre du système invité)."""
    return await _plain("reset", vm, "hard" if hard else "soft")


@tool(CHANGE)
async def vm_suspend(vm: str) -> str:
    """Met une VM en veille (état mémoire sauvegardé)."""
    return await _plain("suspend", vm, "soft")


# ─────────────────────────── 6-10 : snapshots et clone ───────────────────────────

@tool(READ)
async def snapshot_list(vm: str) -> str:
    """Liste les snapshots d'une VM sous forme d'arbre."""
    return await _plain("listSnapshots", vm, "showTree")


@tool(CHANGE)
async def snapshot_take(vm: str, name: str) -> str:
    """Prend un snapshot (à faire avant toute modification importante)."""
    return await _plain("snapshot", vm, check_arg(name, "Nom de snapshot"), timeout=1800)


@tool(DANGER)
async def snapshot_revert(vm: str, name: str) -> str:
    """Revient à un snapshot : tout ce qui a été fait depuis est perdu. Refusé sur une VM protégée."""
    cfg, v = _ctx(vm)
    _guard_protected(cfg, v, "retour à un snapshot")
    return (await _vmrun().run("revertToSnapshot", str(v.vmx), check_arg(name, "Nom de snapshot"),
                               timeout=1800, vm_password=_vp(v))).output or "OK"


@tool(DANGER)
async def snapshot_delete(vm: str, name: str, with_children: bool = False) -> str:
    """Supprime un snapshot (et ses enfants si with_children). Refusé sur une VM protégée."""
    cfg, v = _ctx(vm)
    _guard_protected(cfg, v, "suppression de snapshot")
    args = [check_arg(name, "Nom de snapshot")] + (["andDeleteChildren"] if with_children else [])
    return (await _vmrun().run("deleteSnapshot", str(v.vmx), *args, timeout=3600, vm_password=_vp(v))).output or "OK"


@tool(CHANGE)
async def vm_clone(vm: str, new_name: str, linked: bool = False, snapshot: str | None = None) -> str:
    """Clone une VM dans le dossier des clones. linked=true (rapide, dépend de l'original) exige un snapshot."""
    cfg, v = _ctx(vm)
    if not VM_NAME.match(new_name):
        raise ValueError("Nouveau nom : lettres, chiffres, espaces, . _ - ( ) ; 64 caractères max")
    if linked and not snapshot:
        raise ValueError("Un clone lié a besoin d'un snapshot source (paramètre snapshot)")
    dest = cfg.clone_dir / new_name / f"{new_name}.vmx"
    if dest.parent.exists():
        raise FileExistsError(f"Le dossier existe déjà : {dest.parent}")
    args = [str(v.vmx), str(dest), "linked" if linked else "full", f"-cloneName={new_name}"]
    if snapshot:
        args.append(f"-snapshot={check_arg(snapshot, 'Nom de snapshot')}")
    out = (await _vmrun().run("clone", *args, timeout=7200, vm_password=_vp(v))).output
    return f"{out or 'OK'}\nClone créé : {new_name} ({dest})"


COMMON_USERS = ("Administrateur", "Administrator", "root", "vmws")


def _workstation_open() -> bool:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq vmware.exe", "/NH"], capture_output=True,
                         text=True, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    return "vmware.exe" in out.casefold()


def _pending_file() -> Path:
    """VM supprimées pendant que Workstation était ouvert : à retirer de sa bibliothèque plus tard."""
    p = config_path().with_name("bibliotheque-a-nettoyer.txt")
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _flush_pending_forget() -> None:
    """Workstation fermé : retire de la bibliothèque les VM supprimées entre-temps (jamais une VM dont le
    .vmx existe : seulement celles que vm_delete a effacées, pas celles d'un disque débranché)."""
    p = _pending_file()
    if not p.is_file() or _workstation_open():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        vmx = Path(line.strip())
        if line.strip() and Path(vmx.anchor).exists() and not vmx.exists():
            forget(vmx)
    p.unlink()


def _pid_alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                         creationflags=subprocess.CREATE_NO_WINDOW).stdout
    return f" {pid} " in out


def _lock_owners(vmx: Path) -> list[str]:
    """Processus encore vivants qui verrouillent la VM (`<vmx>.lck\\M*.lck`). Un verrou périmé ne compte pas."""
    owners = []
    for f in vmx.with_name(vmx.name + ".lck").glob("*.lck"):
        try:
            m = re.search(rb"\s(\d+)-\d+\(([\w.-]+)\)", f.read_bytes())
        except OSError:
            continue
        if m and _pid_alive(int(m.group(1))):
            owners.append(m.group(2).decode("ascii", "replace"))
    return owners


def _close_tab(name: str) -> bool:
    """Ferme l'onglet Workstation de la VM (éteinte) sans souris ni clavier : voir close_tab.ps1."""
    script = Path(__file__).with_name("close_tab.ps1")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-File", str(script), "-Name", name], capture_output=True, timeout=60,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    if r.returncode == 0:
        time.sleep(1)  # le temps que Workstation relâche le verrou
    return r.returncode == 0


@tool(DANGER)
async def vm_delete(vm: str, confirm: str) -> str:
    """Supprime DÉFINITIVEMENT une VM et tous ses fichiers (ni corbeille, ni retour possible).

    À n'appeler qu'après l'accord explicite de l'utilisateur pour CETTE VM : confirm doit reprendre
    exactement son nom affiché. Refusé si la VM est protégée, allumée (vm_stop d'abord), introuvable
    (disque débranché ?) ou si un clone lié en dépend. Nettoie ensuite la bibliothèque Workstation,
    les mots de passe de la VM dans le coffre et sa section de config.toml.
    """
    cfg, v = _ctx(vm)
    if confirm.strip() != v.name:
        raise ValueError(f"Confirmation refusée : confirm doit valoir exactement « {v.name} »")
    _guard_protected(cfg, v, "suppression de VM")
    if str(v.vmx).casefold() in (await _vmrun().run("list")).output.casefold():
        raise RuntimeError(f"« {v.name} » est allumée : l'arrêter d'abord (vm_stop)")
    if _lock_owners(v.vmx):  # ouverte dans un onglet de Workstation : vmrun refuserait (« Autorisations insuffisantes »)
        if not await asyncio.to_thread(_close_tab, v.name) or _lock_owners(v.vmx):
            raise RuntimeError(f"« {v.name} » est ouverte dans Workstation et son onglet n'a pas pu être fermé : "
                               "fermer l'onglet à la main, puis recommencer.")
    if deps := linked_clones(cfg, v):
        raise RuntimeError(f"Clones liés qui dépendent de « {v.name} » : {', '.join(d.name for d in deps)}. "
                           "Les supprimer d'abord.")
    vp = _vp(v)
    await _vmrun().run("deleteVM", str(v.vmx), timeout=1800, vm_password=vp)
    if not Path(v.vmx.anchor).exists():
        raise RuntimeError(f"Le disque {v.vmx.anchor} a disparu pendant la suppression : rien n'est vérifié. "
                           "Le rebrancher, lancer chkdsk, puis recommencer.")
    if v.vmx.exists():
        raise RuntimeError(f"vmrun n'a pas renvoyé d'erreur mais {v.vmx} existe encore")
    report = [f"VM « {v.name} » supprimée ({v.vmx.parent})."]
    left = sorted(p.name for p in v.vmx.parent.iterdir()) if v.vmx.parent.is_dir() else []
    if left:
        report.append(f"Restent dans le dossier (non supprimés, à vérifier) : {', '.join(left)}")
    if _workstation_open():
        with _pending_file().open("a", encoding="utf-8") as f:
            f.write(f"{v.vmx}\n")
        report.append("Workstation est ouvert : la VM sera retirée de sa bibliothèque au premier appel d'un outil "
                      "vmws une fois Workstation fermé (ou à la main : clic droit > Supprimer).")
    elif forget(v.vmx):
        report.append("Retirée de la bibliothèque Workstation.")
    users = [cfg.vm(v.name).user or "", *COMMON_USERS]
    n = vault.forget_vm(v.name, users)
    report.append(f"Coffre : {n} mot(s) de passe propre(s) à la VM effacé(s).")
    if remove_vm_section(v.name):
        report.append("Section retirée de config.toml.")
    return "\n".join(report)


def _guard_encrypted(vm: VM) -> None:
    if vm.encrypted:
        raise PermissionError(f"« {vm.name} » est chiffrée : sa configuration est dans un bloc chiffré du .vmx, "
                              "à modifier dans Workstation (Paramètres de la VM)")


def _host_memory_mb() -> int:
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    st = MEMORYSTATUSEX(dwLength=ctypes.sizeof(MEMORYSTATUSEX))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
    return int(st.ullTotalPhys // 2**20) // 4 * 4


async def _is_running(vm: VM) -> bool:
    return str(vm.vmx).casefold() in (await _vmrun().run("list")).output.casefold()


@tool(CHANGE)
async def vm_set_network(vm: str, network: str, adapter: int = 0) -> str:
    """Change le réseau d'une carte de la VM : nat, bridged, hostonly ou VMnetN (ex. VMnet2).

    La VM doit être éteinte (vm_stop d'abord). adapter = numéro de carte (0 = la première).
    Effet au prochain démarrage ; dans la VM, renouveler ensuite l'adresse IP si besoin."""
    cfg, v = _ctx(vm)
    _guard_protected(cfg, v, "changement de réseau")
    _guard_encrypted(v)
    if await _is_running(v):
        raise RuntimeError(f"« {v.name} » est allumée : l'arrêter d'abord (vm_stop)")
    old, new = set_network(v.vmx, network, adapter)
    return f"« {v.name} », carte ethernet{adapter} : {old} → {new}."


@tool(READ)
async def vm_info(vm: str) -> dict:
    """Configuration matérielle d'une VM : mémoire, processeurs, cartes réseau (réseau, modèle, MAC),
    disques (emplacement, taille), lecteurs CD, micrologiciel, TPM, état."""
    _, v = _ctx(vm)
    info = {"nom": v.name, "fichier": str(v.vmx), "état": "allumée" if await _is_running(v) else "éteinte",
            "chiffrée": v.encrypted}
    if v.encrypted:
        info["note"] = "VM chiffrée : configuration illisible hors de Workstation"
        return info
    return info | hardware(v.vmx)


@tool(CHANGE)
async def vm_configure(vm: str, memory_mb: int | None = None, cpus: int | None = None,
                       add_network: str | None = None, add_disk_gb: int | None = None,
                       remove_network: int | None = None, remove_disk: str | None = None) -> str:
    """Change le matériel d'une VM éteinte (vm_stop d'abord) : mémoire en Mo (multiple de 4), nombre de
    processeurs (un seul socket), ajout d'une carte réseau (nat, bridged, hostonly ou VMnetN, même modèle que
    la première carte) et/ou d'un disque neuf de add_disk_gb Go (extensible, sur le contrôleur du premier disque).
    remove_network = numéro de carte à retirer ; remove_disk = emplacement du disque à débrancher (ex. nvme0:1,
    voir vm_info ; jamais le disque de démarrage ; son fichier .vmdk reste dans le dossier).
    Effet au prochain démarrage. Un disque ajouté est vide : le partitionner dans la VM."""
    cfg, v = _ctx(vm)
    _guard_protected(cfg, v, "changement de matériel")
    _guard_encrypted(v)
    if await _is_running(v):
        raise RuntimeError(f"« {v.name} » est allumée : l'arrêter d'abord (vm_stop)")
    disk, vmdk = None, None
    if add_disk_gb is not None:
        if not 1 <= add_disk_gb <= 8192:
            raise ValueError("Taille du disque : 1 à 8192 Go")
        slot = next_disk_slot(v.vmx)
        n = 2
        while (v.vmx.parent / f"{v.vmx.stem}-disque{n}.vmdk").exists():
            n += 1
        vmdk = v.vmx.parent / f"{v.vmx.stem}-disque{n}.vmdk"
        vdisk = _vmrun().path.parent / "vmware-vdiskmanager.exe"
        r = await asyncio.to_thread(subprocess.run, [str(vdisk), "-c", "-s", f"{add_disk_gb}GB", "-a", "lsilogic",
                                                     "-t", "0", str(vmdk)], capture_output=True, timeout=120)
        if r.returncode or not vmdk.exists():
            raise RuntimeError("Création du disque échouée : " + (r.stdout + r.stderr).decode("utf-8", "replace")[-300:])
        disk = (slot, vmdk.name)
    try:
        done = configure(v.vmx, memory_mb, cpus, add_network, disk, remove_network, remove_disk,
                         max_memory_mb=_host_memory_mb(),
                         max_cpus=os.cpu_count() or 1, windows=v.is_windows)
    except Exception:
        if vmdk and vmdk.exists():
            vmdk.unlink()  # disque créé pour rien : on ne laisse pas de fichier orphelin
        raise
    return f"« {v.name} » : " + " ; ".join(done) + ". Effet au prochain démarrage."


def _in_library(vmx: Path) -> bool:
    return any(str(e.vmx).casefold() == str(vmx).casefold() for e in read_inventory())


@tool(CHANGE)
async def vm_register(vm: str) -> str:
    """Inscrit dans la bibliothèque de Workstation une VM créée par script (sans la démarrer).

    Ouvre la VM dans Workstation (qui se lance s'il est fermé) : c'est lui qui l'ajoute à sa bibliothèque.
    L'onglet ouvert verrouille la VM ; vm_delete le ferme lui-même au besoin."""
    _, v = _ctx(vm)
    if _in_library(v.vmx):
        return f"« {v.name} » est déjà dans la bibliothèque."
    vmware = _vmrun().path.parent / "vmware.exe"
    if not vmware.is_file():
        raise FileNotFoundError(f"vmware.exe introuvable à côté de vmrun ({vmware})")
    subprocess.Popen([str(vmware), str(v.vmx)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=subprocess.DETACHED_PROCESS)
    for _ in range(30):
        await asyncio.sleep(1)
        if _in_library(v.vmx):
            return f"« {v.name} » ajoutée à la bibliothèque Workstation (ouverte dans un onglet, éteinte)."
    return (f"« {v.name} » est ouverte dans Workstation ; elle apparaîtra dans le fichier de bibliothèque "
            "quand Workstation l'enregistrera (au plus tard à sa fermeture).")


# ─────────────────────────── 11-15 : invité ───────────────────────────

@tool(READ)
async def guest_ip(vm: str, wait: bool = True, timeout_s: int = 300) -> str:
    """Adresse IP de l'invité. wait=true attend que les VMware Tools répondent (utile après un démarrage)."""
    return await _plain("getGuestIPAddress", vm, *(["-wait"] if wait else []), timeout=timeout_s)


@tool(READ)
async def guest_tools_state(vm: str) -> str:
    """État des VMware Tools dans l'invité (running = l'invité est prêt pour guest_exec)."""
    return await _plain("checkToolsState", vm)


@tool(CHANGE)
async def guest_copy_to(vm: str, local_file: str, guest_path: str, user: str | None = None) -> str:
    """Copie un fichier du dossier d'échange de l'hôte (chemin relatif) vers l'invité."""
    cfg, v = _ctx(vm)
    src = _exchange_path(cfg, local_file)
    if not src.is_file():
        raise FileNotFoundError(f"Absent du dossier d'échange : {local_file}")
    u, pw = _creds(cfg, v, user)
    await _vmrun().run("CopyFileFromHostToGuest", str(v.vmx), str(src), check_arg(guest_path, "Chemin invité"),
                       user=u, password=pw, timeout=3600, vm_password=_vp(v))
    return f"Copié : {src} → {guest_path}"


@tool(CHANGE)
async def guest_copy_from(vm: str, guest_path: str, local_file: str, user: str | None = None,
                          overwrite: bool = False) -> str:
    """Copie un fichier de l'invité vers le dossier d'échange de l'hôte (chemin relatif)."""
    cfg, v = _ctx(vm)
    dst = _exchange_path(cfg, local_file)
    if dst.exists() and not overwrite:
        raise FileExistsError(f"Existe déjà : {dst} (overwrite=true pour remplacer)")
    dst.parent.mkdir(parents=True, exist_ok=True)
    u, pw = _creds(cfg, v, user)
    await _vmrun().run("CopyFileFromGuestToHost", str(v.vmx), check_arg(guest_path, "Chemin invité"), str(dst),
                       user=u, password=pw, timeout=3600, vm_password=_vp(v))
    return f"Copié : {guest_path} → {dst}"


@tool(READ)
async def vm_screenshot(vm: str, user: str | None = None) -> Image:
    """Capture l'écran de la VM. Exige des VMware Tools en marche et un compte invité (limite de vmrun)."""
    cfg, v = _ctx(vm)
    u, pw = _try_creds(cfg, v, user)
    out = cfg.exchange_dir / "captures" / f"{re.sub(r'[^\w-]', '_', v.name)}-{time.strftime('%Y%m%d-%H%M%S')}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    await _vmrun().run("captureScreen", str(v.vmx), str(out), user=u, password=pw, vm_password=_vp(v))
    return Image(path=out)


# ─────────────────────────── administration : scripts dans la VM ───────────────────────────

@tool(DANGER)
async def guest_exec(vm: str, script: str, user: str | None = None, background: bool = False,
                     timeout_s: int = 600) -> dict:
    """Exécute un script dans la VM et renvoie sa sortie et son code de retour.

    VM Windows : PowerShell (exécuté avec le compte invité, ex. Administrateur).
    VM Linux : bash (utilise sudo dans le script si besoin).
    Secrets : écrire {{secret:NOM}} (valeur saisie par l'utilisateur avec `vmws-mcp set-secret NOM`) ;
    ils sont masqués (***) dans la sortie.
    background=true pour les tâches longues ou qui redémarrent la VM : renvoie un job_id à suivre avec guest_job.
    Si le délai timeout_s est dépassé, la tâche continue et devient suivable avec guest_job.
    """
    cfg, v = _ctx(vm)
    u, pw = _creds(cfg, v, user)
    return await GuestRunner(_vmrun(), cfg).exec(v, u, pw, script, background, float(timeout_s), _vp(v))


@tool(READ)
async def guest_job(job_id: str, wait_s: int = 0) -> dict:
    """État d'une tâche lancée par guest_exec. wait_s : attendre jusqu'à N secondes qu'elle se termine."""
    cfg = load_config()
    job = Job.load(cfg, job_id)
    pw = get_guest_password(job.vm_name, job.user)
    vp = _vp(VM(job.vm_name, Path(job.vmx)))
    runner = GuestRunner(_vmrun(), cfg)
    deadline = time.monotonic() + max(0, min(wait_s, 3600))
    while True:
        result = await runner.collect(job, pw, vp)
        if result["status"] == "terminé" or time.monotonic() >= deadline:
            return result
        await asyncio.sleep(10)


def serve() -> None:
    mcp.run("stdio")
