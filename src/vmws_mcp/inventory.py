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


PREFERENCES = INVENTORY.with_name("preferences.ini")


def default_vm_dir(prefs: Path = PREFERENCES) -> Path:
    """Dossier des VM réglé dans Workstation (Préférences > Espace de travail), sinon Documents/Virtual Machines."""
    try:
        m = re.search(r'^prefvmx\.defaultVMPath\s*=\s*"([^"]+)"', _decode(prefs.read_bytes()), re.M)
    except OSError:
        m = None
    if m and Path(m.group(1)).is_dir():
        return Path(m.group(1))
    return Path.home() / "Documents" / "Virtual Machines"


def known_vms(cfg: Config, inventory: Path = INVENTORY, vm_dir: Path | None = None) -> list[VM]:
    """Bibliothèque Workstation + dossier des clones + dossier des VM de Workstation (VM créées par script)."""
    seen: dict[str, VM] = {}
    extra = scan_dir(vm_dir if vm_dir is not None else default_vm_dir())
    for vm in read_inventory(inventory) + scan_dir(cfg.clone_dir) + extra:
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


def linked_clones(cfg: Config, target: VM, inventory: Path = INVENTORY) -> list[VM]:
    """VM connues dont un disque a pour parent un disque de `target` (clones liés) : la supprimer les casserait."""
    folder = target.vmx.parent.resolve()
    found = []
    for vm in known_vms(cfg, inventory):
        if not vm.vmx.is_file() or vm.vmx.parent.resolve() == folder:
            continue
        for vmdk in vm.vmx.parent.glob("*.vmdk"):
            with vmdk.open("rb") as f:  # descripteur seul, ou intégré au début d'un disque sparse
                head = f.read(65536)
            m = re.search(rb'^parentFileNameHint\s*=\s*"([^"]+)"', head, re.M)
            if m and (vm.vmx.parent / _decode(m.group(1))).resolve().parent == folder:
                found.append(vm)
                break
    return found


def forget(vmx: Path, inventory: Path = INVENTORY) -> bool:
    """Retire une VM de la bibliothèque Workstation comme le fait son interface : l'entrée vmlistN ne garde
    que `config = ""`, le bloc indexN correspondant disparaît (les suivants sont renumérotés).
    Workstation doit être fermé, sinon il réécrira le fichier en quittant. Copie de sauvegarde : .vmls.bak."""
    if not inventory.is_file():
        return False
    raw = inventory.read_bytes()
    enc = re.search(rb'^\.encoding\s*=\s*"([^"]+)"', raw, re.M)
    encoding = enc.group(1).decode("ascii", "replace") if enc else "utf-8"
    text = raw.decode("latin-1")  # aller-retour octet pour octet : rien d'autre n'est modifié
    want = str(vmx).encode(encoding, errors="replace").decode("latin-1").casefold()

    entries = {k for k, v in re.findall(r'^(vmlist\d+)\.config = "(.*)"\r?$', text, re.M) if v.casefold() == want}
    indexes = {k for k, v in re.findall(r'^index(\d+)\.id = "(.*)"\r?$', text, re.M) if v.casefold() == want}
    if not entries and not indexes:
        return False
    out, renum, n = [], {}, 0
    for i in sorted({int(k) for k in re.findall(r"^index(\d+)\.", text, re.M)}):
        if str(i) not in indexes:
            renum[str(i)], n = str(n), n + 1
    for line in text.splitlines(keepends=True):
        m = re.match(r"(vmlist\d+)\.(\w+)", line)
        if m and m.group(1) in entries:
            if m.group(2) == "config":
                out.append(f'{m.group(1)}.config = ""' + line[len(line.rstrip("\r\n")):])
            continue
        m = re.match(r"index(\d+)\.", line)
        if m:
            if m.group(1) in indexes:
                continue
            line = f"index{renum[m.group(1)]}." + line[m.end():]
        elif line.startswith("index.count ="):
            line = re.sub(r'"\d+"', f'"{n}"', line)
        out.append(line)
    inventory.with_suffix(".vmls.bak").write_bytes(raw)
    inventory.write_bytes("".join(out).encode("latin-1"))
    return True


STANDARD_NETS = {"bridged": "bridged", "vmnet0": "bridged", "hostonly": "hostonly", "vmnet1": "hostonly",
                 "nat": "nat", "vmnet8": "nat"}


def set_network(vmx: Path, network: str, adapter: int = 0) -> tuple[str, str]:
    """Branche la carte ethernet<adapter> d'une VM éteinte sur nat, bridged, hostonly ou VMnetN (réseau perso).

    Modifie le .vmx ligne par ligne (encodage et fins de ligne conservés). Renvoie (ancien, nouveau)."""
    net = network.strip().casefold().replace("-", "").replace(" ", "")
    if net in STANDARD_NETS:
        ctype, vnet = STANDARD_NETS[net], None
    elif m := re.fullmatch(r"vmnet(\d{1,2})", net):
        if int(m.group(1)) > 19:
            raise ValueError("VMnet0 à VMnet19 seulement")
        ctype, vnet = "custom", f"VMnet{int(m.group(1))}"
    else:
        raise ValueError(f"Réseau inconnu : {network!r} (nat, bridged, hostonly ou VMnetN)")
    if not 0 <= adapter <= 9:
        raise ValueError("Carte réseau : 0 à 9")
    raw = vmx.read_bytes()
    text = raw.decode("latin-1")  # aller-retour octet pour octet
    p = f"ethernet{adapter}"
    if not re.search(rf'^{p}\.present\s*=\s*"TRUE"', text, re.M | re.I):
        raise ValueError(f"La VM n'a pas de carte {p} (ajouter la carte dans Workstation)")
    vals = read_vmx(vmx)
    old_type = vals.get(f"{p}.connectiontype", "bridged")
    old = vals.get(f"{p}.vnet", old_type) if old_type == "custom" else old_type
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = [ln for ln in text.splitlines(keepends=True)
             if not re.match(rf"{p}\.(connectionType|vnet)\s*=", ln, re.I)]
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += nl
    lines.append(f'{p}.connectionType = "{ctype}"{nl}')
    if vnet:
        lines.append(f'{p}.vnet = "{vnet}"{nl}')
    vmx.write_bytes("".join(lines).encode("latin-1"))
    return old, vnet or ctype
