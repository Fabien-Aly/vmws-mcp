"""Outils communs aux scripts de création de VM (new_win11_vm.py, new_debian_vm.py, finish_vm.py)."""

import os
import re
import secrets
import socket
import string
import subprocess
import sys
import time
from pathlib import Path

import keyring
from vmws_mcp import inventory
from vmws_mcp.vmrun import find_vmrun  # registre, VMRUN_PATH ou Program Files : marche sur tout PC

VMRUN = str(find_vmrun())
WS_DIR = Path(VMRUN).parent  # dossier d'installation de Workstation
VDISK = str(WS_DIR / "vmware-vdiskmanager.exe")
SERVICE = "vmws-mcp"
TOOLS_DIR = Path(__file__).resolve().parent


def default_vm_dir() -> str:
    """Dossier des VM réglé dans Workstation (Préférences > Espace de travail), sinon Documents/Virtual Machines."""
    return str(inventory.default_vm_dir())  # même règle que le serveur MCP, qui y trouve les VM créées ici


def lab_password(vm: str, users: tuple[str, ...], length: int = 8) -> tuple[str, bool]:
    """Mot de passe court des comptes de la VM (préférence CEO 2026-12-07).

    Si le CEO l'a enregistré avant (`vmws-mcp set-credential "<VM>" <compte>`), on le reprend ;
    sinon on en génère un court (lettres + chiffres). Rangé dans le coffre pour chaque compte,
    jamais affiché. Renvoie (mot de passe, généré ?)."""
    for user in users:
        known = keyring.get_password(SERVICE, f"{vm.casefold()}|{user.casefold()}")
        if known:
            break
    generated = not known
    if generated:
        alphabet = string.ascii_letters + string.digits
        while True:  # au moins une minuscule, une majuscule, un chiffre
            known = "".join(secrets.choice(alphabet) for _ in range(length))
            if re.search(r"[a-z]", known) and re.search(r"[A-Z]", known) and re.search(r"\d", known):
                break
    for user in users:
        keyring.set_password(SERVICE, f"{vm.casefold()}|{user.casefold()}", known)
    return known, generated


def _port_listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def free_vnc_port(vm_parent: Path, start: int = 5971) -> int:
    """Port VNC libre : ni déclaré par un autre .vmx du dossier des VM, ni déjà ouvert."""
    used = set()
    for vmx in vm_parent.glob("*/*.vmx"):
        m = re.search(r'RemoteDisplay\.vnc\.port\s*=\s*"(\d+)"', vmx.read_text(encoding="utf-8", errors="replace"))
        if m:
            used.add(int(m.group(1)))
    port = start
    while port in used or _port_listening(port):
        port += 1
    return port


def start_vm(vmx: Path, gui: bool = True) -> None:
    """Démarre la VM sans attendre l'interface Workstation (elle garderait la main)."""
    subprocess.Popen([VMRUN, "-T", "ws", "start", str(vmx), "gui" if gui else "nogui"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=subprocess.CREATE_NO_WINDOW)


def press_space(port: int, seconds: float) -> None:
    """Appuie sur Espace par VNC (« Press any key to boot from CD or DVD »)."""
    subprocess.run([sys.executable, str(TOOLS_DIR / "vnc_space.py"), str(port), str(seconds)], check=True)


def wait_running(vmx: Path, timeout: float = 60) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        out = subprocess.run([VMRUN, "-T", "ws", "list"], capture_output=True, text=True).stdout
        if str(vmx).casefold() in out.casefold():
            return
        time.sleep(1)
    raise SystemExit("la VM n'a pas démarré")


def register(vm: str, user: str) -> None:
    """Déclare le compte invité utilisé par vmws pour cette VM."""
    cfg = Path.home() / ".vmws-mcp" / "config.toml"
    cfg.parent.mkdir(exist_ok=True)
    text = cfg.read_text(encoding="utf-8") if cfg.exists() else ""
    if f'[vms."{vm}"]' not in text:
        cfg.write_text(text + f'\n[vms."{vm}"]\nuser = "{user}"\n', encoding="utf-8")


def write_vmx(path: Path, settings: dict[str, str]) -> None:
    path.write_text("".join(f'{k} = "{v}"\n' for k, v in settings.items()), encoding="utf-8")


def make_disk(vmdk: Path, size_gb: int) -> None:
    subprocess.run([VDISK, "-c", "-s", f"{size_gb}GB", "-a", "lsilogic", "-t", "0", str(vmdk)],
                   check=True, capture_output=True)
