"""Coupe ou rétablit le DHCP VMware d'un réseau virtuel, sans l'Éditeur de réseau virtuel.

`python vmnet_dhcp.py status [vmnet8]`   (sans droits administrateur)
`python vmnet_dhcp.py off vmnet8`        (ouvre une fenêtre UAC : l'utilisateur clique « Oui »)
`python vmnet_dhcp.py on vmnet8`

Même effet que la case « Utiliser le service DHCP local » de l'éditeur : `UseDHCP` dans le registre
(HKLM\\SOFTWARE\\VMware, Inc.\\VMnetLib\\VMnetConfig\\vmnetN\\DHCP), puis `vnetlib -- update dhcp vmnetN`
qui régénère `%ProgramData%\\VMware\\vmnetdhcp.conf`, puis redémarrage du service VMnetDHCP.
Avant toute modification : sauvegarde de la clé (.reg) et du .conf dans ~/.vmws-mcp/backup/."""

import ctypes
import datetime
import ipaddress
import os
import re
import shutil
import subprocess
import sys
import time
import winreg
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _vmtools import WS_DIR  # noqa: E402

VNETLIB = WS_DIR / "vnetlib.exe"
KEY = r"SOFTWARE\VMware, Inc.\VMnetLib\VMnetConfig"
CONF = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "VMware" / "vmnetdhcp.conf"
BACKUP = Path.home() / ".vmws-mcp" / "backup"


def read(vnet: str, sub: str = "", name: str = ""):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{KEY}\{vnet}" + (rf"\{sub}" if sub else "")) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def subnet(vnet: str) -> str | None:
    addr = read(vnet, "", "IPSubnetAddress")
    return addr.strip() if addr else None


def conf_has(net: str | None) -> bool:
    if not net or not CONF.exists():
        return False
    return re.search(rf"^subnet {re.escape(net)} ", CONF.read_text(encoding="utf-8", errors="replace"), re.M) is not None


def service_state() -> str:
    out = subprocess.run(["sc", "query", "VMnetDHCP"], capture_output=True, text=True).stdout
    m = re.search(r"STATE\s*:\s*\d+\s+(\w+)", out)
    return m[1] if m else "?"


def status(vnet: str) -> str:
    use = read(vnet, "DHCP", "UseDHCP")
    net = subnet(vnet)
    rng = f"{(read(vnet, 'DHCP', 'DHCPLeaseBeginIP') or '').strip()}-{(read(vnet, 'DHCP', 'DHCPLeaseEndIP') or '').strip()}"
    etat = "activé" if use == 1 else "désactivé" if use == 0 else "non configuré"
    return (f"{vnet} ({net or 'sans sous-réseau'}) : DHCP VMware {etat}, plage {rng.strip('-') or 'défaut'}, "
            f"dans vmnetdhcp.conf : {'oui' if conf_has(net) else 'non'} | service VMnetDHCP : {service_state()}")


def vnetlib(*args: str) -> None:
    subprocess.run([str(VNETLIB), "--", *args], capture_output=True, timeout=120)


def apply(vnet: str, enable: bool, log: Path) -> None:
    """Partie exécutée avec les droits administrateur."""
    lines = []
    try:
        BACKUP.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        subprocess.run(["reg", "export", rf"HKLM\{KEY}\{vnet}", str(BACKUP / f"{vnet}-{stamp}.reg"), "/y"],
                       capture_output=True)
        if CONF.exists():
            shutil.copy2(CONF, BACKUP / f"vmnetdhcp-{stamp}.conf")
        lines.append(f"sauvegarde : {BACKUP} ({stamp})")
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, rf"{KEY}\{vnet}\DHCP", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "UseDHCP", 0, winreg.REG_DWORD, 1 if enable else 0)
        vnetlib("stop", "dhcp")
        vnetlib("update", "dhcp", vnet)
        net = subnet(vnet)
        if not enable and conf_has(net):  # vnetlib n'a pas retiré le bloc : on le retire nous-mêmes
            text = CONF.read_text(encoding="utf-8", errors="replace")
            text = re.sub(rf"^subnet {re.escape(net)} .*?^\}}\n", "", text, flags=re.M | re.S)
            CONF.write_text(text, encoding="utf-8")
            lines.append("bloc retiré de vmnetdhcp.conf à la main")
        vnetlib("start", "dhcp")
        time.sleep(2)
        if service_state() != "RUNNING":
            subprocess.run(["sc", "start", "VMnetDHCP"], capture_output=True)
        lines.append(status(vnet))
    except Exception as e:  # noqa: BLE001 : remonté à la fenêtre non élevée
        lines.append(f"ERREUR : {e!r}")
    log.write_text("\n".join(lines), encoding="utf-8")


def elevate(argv: list[str]) -> str:
    """Relance ce script en administrateur (fenêtre UAC) et attend son résultat."""
    log = BACKUP / f"last-run-{os.getpid()}.log"
    BACKUP.mkdir(parents=True, exist_ok=True)
    params = subprocess.list2cmdline([str(Path(__file__).resolve()), *argv, "--log", str(log)])

    class SEI(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("fMask", ctypes.c_ulong), ("hwnd", ctypes.c_void_p),
                    ("lpVerb", ctypes.c_wchar_p), ("lpFile", ctypes.c_wchar_p), ("lpParameters", ctypes.c_wchar_p),
                    ("lpDirectory", ctypes.c_wchar_p), ("nShow", ctypes.c_int), ("hInstApp", ctypes.c_void_p),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", ctypes.c_wchar_p), ("hkeyClass", ctypes.c_void_p),
                    ("dwHotKey", ctypes.c_ulong), ("hIcon", ctypes.c_void_p), ("hProcess", ctypes.c_void_p)]

    sei = SEI(cbSize=ctypes.sizeof(SEI), fMask=0x40, lpVerb="runas", lpFile=sys.executable,
              lpParameters=params, nShow=0)  # 0x40 = SEE_MASK_NOCLOSEPROCESS ; fenêtre cachée
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):
        raise SystemExit("élévation refusée ou annulée (fenêtre UAC)")
    ctypes.windll.kernel32.WaitForSingleObject(sei.hProcess, 180_000)
    ctypes.windll.kernel32.CloseHandle(sei.hProcess)
    return log.read_text(encoding="utf-8") if log.exists() else "aucun résultat (processus élevé interrompu ?)"


def main() -> None:
    args = sys.argv[1:]
    log = None
    if "--log" in args:
        i = args.index("--log")
        log = Path(args[i + 1])
        del args[i:i + 2]
    if not args or args[0] not in ("status", "on", "off"):
        raise SystemExit(__doc__)
    action = args[0]
    vnets = [a.lower() for a in args[1:]] or ["vmnet1", "vmnet8"]
    for v in vnets:
        if not re.fullmatch(r"vmnet\d{1,2}", v):
            raise SystemExit(f"réseau invalide : {v} (attendu : vmnetN)")
    if action == "status":
        print("\n".join(status(v) for v in vnets))
        return
    if len(vnets) != 1:
        raise SystemExit("on/off : un seul réseau à la fois")
    if subnet(vnets[0]) is None:
        raise SystemExit(f"{vnets[0]} n'a pas de sous-réseau configuré dans Workstation")
    if log:  # on est la copie élevée
        apply(vnets[0], action == "on", log)
    elif ctypes.windll.shell32.IsUserAnAdmin():
        tmp = BACKUP / f"last-run-{os.getpid()}.log"
        BACKUP.mkdir(parents=True, exist_ok=True)
        apply(vnets[0], action == "on", tmp)
        print(tmp.read_text(encoding="utf-8"))
    else:
        print(elevate([action, vnets[0]]))


if __name__ == "__main__":
    main()
