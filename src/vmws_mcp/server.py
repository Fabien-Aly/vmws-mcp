"""Serveur MCP vmws : 15 commandes vmrun + exécution de scripts dans la VM (guest_exec / guest_job)."""

from __future__ import annotations

import asyncio
import functools
import re
import time
from functools import lru_cache
from pathlib import Path

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .config import Config, load_config
from .guest import GuestRunner, Job
from .inventory import VM, known_vms, resolve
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
