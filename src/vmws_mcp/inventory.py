"""VM connues : inventaire de VMware Workstation + VM présentes dans clone_dir.

Un outil ne peut viser qu'une VM de cette liste : jamais un chemin .vmx arbitraire.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .config import Config, norm_name

INVENTORY = Path(os.path.expandvars(r"%APPDATA%\VMware\inventory.vmls"))


@dataclass(frozen=True)
class VM:
    name: str
    vmx: Path

    @property
    def guest_os(self) -> str:
        return read_vmx(self.vmx).get("guestos", "")

    @property
    def encrypted(self) -> bool:
        return "encryption.keysafe" in read_vmx(self.vmx)

    @property
    def is_windows(self) -> bool:
        return self.guest_os.lower().startswith("win")


def _decode(raw: bytes) -> str:
    """Les fichiers VMware déclarent leur encodage (souvent windows-1252)."""
    m = re.search(rb'^\.encoding\s*=\s*"([^"]+)"', raw, re.M)
    enc = m.group(1).decode("ascii", "replace") if m else "utf-8"
    try:
        return raw.decode(enc, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def read_vmx(path: Path) -> dict[str, str]:
    try:
        text = _decode(path.read_bytes())
    except OSError:
        return {}
    return {k.lower(): v for k, v in re.findall(r'^\s*([\w.:]+)\s*=\s*"(.*)"\s*$', text, re.M)}


def read_inventory(path: Path = INVENTORY) -> list[VM]:
    if not path.is_file():
        return []
    entries: dict[str, dict[str, str]] = {}
    for key, fld, value in re.findall(
        r'^(vmlist\d+)\.(config|DisplayName)\s*=\s*"(.*)"\s*$', _decode(path.read_bytes()), re.M
    ):
        entries.setdefault(key, {})[fld] = value
    vms = []
    for e in entries.values():
        cfg = e.get("config", "")
        if cfg.lower().endswith(".vmx"):
            vmx = Path(cfg)
            vms.append(VM(name=e.get("DisplayName") or vmx.stem, vmx=vmx))
    return vms


def scan_dir(root: Path) -> list[VM]:
    """VM rangées en <root>/<dossier>/<x>.vmx (les clones créés par vm_clone)."""
    if not root.is_dir():
        return []
    vms = []
    for vmx in sorted(root.glob("*/*.vmx")):
        vms.append(VM(name=read_vmx(vmx).get("displayname") or vmx.stem, vmx=vmx))
    return vms


def known_vms(cfg: Config, inventory: Path = INVENTORY) -> list[VM]:
    seen: dict[str, VM] = {}
    for vm in read_inventory(inventory) + scan_dir(cfg.clone_dir):
        seen.setdefault(str(vm.vmx).casefold(), vm)
    return list(seen.values())


def resolve(cfg: Config, name: str, inventory: Path = INVENTORY) -> VM:
    """Trouve une VM par son nom affiché (ou le chemin .vmx exact d'une VM connue)."""
    vms = known_vms(cfg, inventory)
    wanted = norm_name(name)
    by_name = [vm for vm in vms if norm_name(vm.name) == wanted]
    by_path = [vm for vm in vms if str(vm.vmx).casefold() == name.strip().casefold()]
    found = by_path or by_name
    if len(found) == 1:
        if not found[0].vmx.is_file():
            raise ValueError(f"VM « {found[0].name} » : fichier introuvable ({found[0].vmx}). Disque débranché ?")
        return found[0]
    if len(found) > 1:
        raise ValueError(
            f"Plusieurs VM s'appellent « {name} » : précise le chemin .vmx parmi "
            + ", ".join(str(v.vmx) for v in found)
        )
    names = ", ".join(sorted(v.name for v in vms)) or "aucune"
    raise ValueError(f"VM « {name} » inconnue. VM connues : {names}")
