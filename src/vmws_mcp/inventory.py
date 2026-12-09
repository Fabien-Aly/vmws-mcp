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


def parse_network(network: str) -> tuple[str, str | None]:
    """nat, bridged, hostonly ou VMnetN → (connectionType, vnet ou None)."""
    net = network.strip().casefold().replace("-", "").replace(" ", "")
    if net in STANDARD_NETS:
        return STANDARD_NETS[net], None
    if m := re.fullmatch(r"vmnet(\d{1,2})", net):
        if int(m.group(1)) > 19:
            raise ValueError("VMnet0 à VMnet19 seulement")
        return "custom", f"VMnet{int(m.group(1))}"
    raise ValueError(f"Réseau inconnu : {network!r} (nat, bridged, hostonly ou VMnetN)")


def _rewrite(vmx: Path, drop: str, add: list[tuple[str, str]]) -> None:
    """Retire les lignes dont la clé correspond à la regex `drop`, ajoute `add` en fin de fichier.
    Aller-retour latin-1 octet pour octet : encodage et fins de ligne conservés."""
    text = vmx.read_bytes().decode("latin-1")
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = [ln for ln in text.splitlines(keepends=True) if not (drop and re.match(rf"(?:{drop})\s*=", ln, re.I))]
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += nl
    lines += [f'{k} = "{v}"{nl}' for k, v in add]
    vmx.write_bytes("".join(lines).encode("latin-1"))


def set_network(vmx: Path, network: str, adapter: int = 0) -> tuple[str, str]:
    """Branche la carte ethernet<adapter> d'une VM éteinte sur nat, bridged, hostonly ou VMnetN (réseau perso).

    Modifie le .vmx ligne par ligne (encodage et fins de ligne conservés). Renvoie (ancien, nouveau)."""
    ctype, vnet = parse_network(network)
    if not 0 <= adapter <= 9:
        raise ValueError("Carte réseau : 0 à 9")
    p = f"ethernet{adapter}"
    vals = read_vmx(vmx)
    if vals.get(f"{p}.present", "").upper() != "TRUE":
        raise ValueError(f"La VM n'a pas de carte {p} (l'ajouter : vm_configure(add_network=…))")
    old_type = vals.get(f"{p}.connectiontype", "bridged")
    old = vals.get(f"{p}.vnet", old_type) if old_type == "custom" else old_type
    _rewrite(vmx, rf"{p}\.(connectionType|vnet)", [(f"{p}.connectionType", ctype)] + ([(f"{p}.vnet", vnet)] if vnet else []))
    return old, vnet or ctype


# ─────────────────────────── matériel : lecture et modification ───────────────────────────

DISK_SLOTS = {"nvme": 15, "scsi": 16, "sata": 30, "ide": 2}  # emplacements par contrôleur


def _vmdk_path(vmx: Path, name: str) -> Path:
    return Path(name) if Path(name).is_absolute() else vmx.parent / name


def disk_size_gb(vmdk: Path) -> float | None:
    """Taille déclarée du disque (lignes RW/RDONLY du descripteur, en secteurs de 512 octets)."""
    try:
        with vmdk.open("rb") as f:
            head = f.read(65536)
    except OSError:
        return None
    sectors = sum(int(n) for n in re.findall(rb"^(?:RW|RDONLY)\s+(\d+)\s", head, re.M))
    return round(sectors * 512 / 2**30, 1) if sectors else None


def hardware(vmx: Path) -> dict:
    """Configuration matérielle lue dans le .vmx (VM non chiffrée)."""
    v = read_vmx(vmx)
    nics, disks, cds = [], [], []
    for i in range(10):
        p = f"ethernet{i}"
        if v.get(f"{p}.present", "").upper() != "TRUE":
            continue
        t = v.get(f"{p}.connectiontype", "bridged")
        nics.append({"carte": p, "réseau": v.get(f"{p}.vnet", t) if t == "custom" else t,
                     "modèle": v.get(f"{p}.virtualdev", "?"),
                     "mac": v.get(f"{p}.address") or v.get(f"{p}.generatedaddress") or "?",
                     "branchée au démarrage": v.get(f"{p}.startconnected", "TRUE").upper() != "FALSE"})
    for key in sorted(v):
        m = re.fullmatch(r"((nvme|scsi|sata|ide)\d+:\d+)\.present", key)
        if not m or v[key].upper() != "TRUE":
            continue
        slot, name = m.group(1), v.get(f"{m.group(1)}.filename", "")
        if "cdrom" in v.get(f"{slot}.devicetype", "").lower():
            cds.append({"emplacement": slot, "fichier": name or "?",
                        "branché au démarrage": v.get(f"{slot}.startconnected", "TRUE").upper() != "FALSE"})
        elif name.lower().endswith(".vmdk"):
            disks.append({"emplacement": slot, "fichier": name, "taille_go": disk_size_gb(_vmdk_path(vmx, name))})
    cpus = int(v.get("numvcpus", "1") or 1)
    return {"système": v.get("guestos", "?"), "micrologiciel": v.get("firmware", "bios"),
            "mémoire_mo": int(v.get("memsize", "0") or 0), "processeurs": cpus,
            "cœurs_par_socket": int(v.get("cpuid.corespersocket", str(cpus)) or cpus),
            "tpm": v.get("vtpm.present", "").upper() == "TRUE",
            "cartes_réseau": nics, "disques": disks, "lecteurs_cd": cds}


def next_disk_slot(vmx: Path) -> str:
    """Premier emplacement libre sur le contrôleur du premier disque (ex. nvme0:1)."""
    hw = hardware(vmx)
    if not hw["disques"]:
        raise ValueError("La VM n'a aucun disque : impossible de savoir sur quel contrôleur ajouter le nouveau")
    v = read_vmx(vmx)
    ctrl = hw["disques"][0]["emplacement"].split(":")[0]
    bus = re.match(r"[a-z]+", ctrl).group(0)
    for unit in range(DISK_SLOTS[bus]):
        if bus == "scsi" and unit == 7:  # réservé au contrôleur
            continue
        if v.get(f"{ctrl}:{unit}.present", "").upper() != "TRUE":
            return f"{ctrl}:{unit}"
    raise ValueError(f"Plus d'emplacement libre sur {ctrl}")


def configure(vmx: Path, memory_mb: int | None = None, cpus: int | None = None, add_network: str | None = None,
              add_disk: tuple[str, str] | None = None, remove_network: int | None = None,
              remove_disk: str | None = None, *, max_memory_mb: int, max_cpus: int,
              windows: bool = False) -> list[str]:
    """Modifie le matériel d'une VM éteinte. add_disk = (emplacement, fichier .vmdk déjà créé).
    remove_network = numéro de carte ; remove_disk = emplacement (ex. nvme0:1) : le disque est débranché,
    son fichier reste dans le dossier. Renvoie la liste des changements (texte)."""
    hw, done, drop, add = hardware(vmx), [], [], []
    if remove_network is not None:
        p = f"ethernet{remove_network}"
        if p not in {n["carte"] for n in hw["cartes_réseau"]}:
            raise ValueError(f"Pas de carte {p} (vm_info les liste)")
        drop.append(rf"{p}\.\w+")
        hw["cartes_réseau"] = [n for n in hw["cartes_réseau"] if n["carte"] != p]
        done.append(f"carte {p} retirée")
    if remove_disk is not None:
        slots = [d["emplacement"] for d in hw["disques"]]
        if remove_disk.strip().casefold() not in slots:
            raise ValueError(f"Pas de disque en {remove_disk} (disques : {', '.join(slots) or 'aucun'})")
        if remove_disk.strip().casefold() == slots[0]:
            raise ValueError(f"{slots[0]} est le disque de démarrage : refusé")
        slot = remove_disk.strip().casefold()
        name = next(d["fichier"] for d in hw["disques"] if d["emplacement"] == slot)
        drop.append(rf"{re.escape(slot)}\.\w+")
        done.append(f"disque {name} débranché de {slot} (le fichier reste dans le dossier de la VM)")
    if memory_mb is not None:
        if memory_mb < 256 or memory_mb % 4 or memory_mb > max_memory_mb:
            raise ValueError(f"Mémoire : multiple de 4, de 256 à {max_memory_mb} Mo (RAM de l'hôte)")
        drop.append(r"memsize")
        add.append(("memsize", str(memory_mb)))
        done.append(f"mémoire {hw['mémoire_mo']} → {memory_mb} Mo")
    if cpus is not None:
        if not 1 <= cpus <= max_cpus:
            raise ValueError(f"Processeurs : 1 à {max_cpus} (processeurs logiques de l'hôte)")
        drop += [r"numvcpus", r"cpuid\.coresPerSocket"]
        add += [("numvcpus", str(cpus)), ("cpuid.coresPerSocket", str(cpus))]  # un seul socket (Windows client : 2 max)
        done.append(f"processeurs {hw['processeurs']} → {cpus}")
    if add_network is not None:
        ctype, vnet = parse_network(add_network)
        used = {int(n["carte"][8:]) for n in hw["cartes_réseau"]}
        free = [i for i in range(10) if i not in used]
        if not free:
            raise ValueError("Déjà 10 cartes réseau")
        p = f"ethernet{free[0]}"
        model = hw["cartes_réseau"][0]["modèle"] if hw["cartes_réseau"] else ("e1000e" if windows else "vmxnet3")
        drop.append(rf"{p}\.\w+")
        add += [(f"{p}.present", "TRUE"), (f"{p}.virtualDev", model), (f"{p}.connectionType", ctype)]
        add += [(f"{p}.vnet", vnet)] if vnet else []
        add += [(f"{p}.addressType", "generated"), (f"{p}.startConnected", "TRUE")]
        done.append(f"carte {p} ajoutée ({model}, {vnet or ctype})")
    if add_disk is not None:
        slot, name = add_disk
        drop.append(rf"{re.escape(slot)}\.\w+")
        add += [(f"{slot}.present", "TRUE"), (f"{slot}.fileName", name)]
        done.append(f"disque {name} ajouté en {slot}")
    if not done:
        raise ValueError("Rien à changer : préciser memory_mb, cpus, add_network, add_disk_gb, remove_network ou remove_disk")
    _rewrite(vmx, "|".join(drop), add)
    return done
