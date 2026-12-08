"""Crée une VM VIDE (disque vierge, sans système) qui démarre sur le réseau (PXE), cible d'un
déploiement FOG / WDS : `python new_empty_vm.py <NOM> --os win11|debian [--net vmnet1] [--memory 2048]
[--cpus 1] [--disk 20] [--nic e1000e|vmxnet3]`.

- Firmware EFI, disque NVMe : même matériel que les VM créées par new_win11_vm.py / new_debian_vm.py,
  pour qu'une image capturée sur l'une se déploie sur l'autre.
- Disque vierge : le firmware EFI essaie le disque, puis démarre tout seul sur la carte réseau (PXE).
- Écran visible par VNC (port libre choisi automatiquement ; `vnc_shot.py <port> <png>`).
"""

import argparse
from pathlib import Path

from _vmtools import default_vm_dir, free_vnc_port, make_disk, write_vmx

ap = argparse.ArgumentParser(description="Crée une VM vide qui démarre en PXE")
ap.add_argument("name")
ap.add_argument("--os", choices=("win11", "debian"), required=True, help="système qui y sera déployé")
ap.add_argument("--dir", default=default_vm_dir())
ap.add_argument("--net", default="vmnet1", help="réseau : nat, hostonly, bridged ou vmnetN")
ap.add_argument("--nic", help="modèle de carte (défaut : e1000e pour win11, vmxnet3 pour debian)")
ap.add_argument("--memory", type=int, default=2048)
ap.add_argument("--cpus", type=int, default=1)
ap.add_argument("--disk", type=int, default=20, help="Go")
args = ap.parse_args()

NAME = args.name
VMDIR = Path(args.dir) / NAME
if VMDIR.exists():
    raise SystemExit(f"{VMDIR} existe déjà")
VNC_PORT = free_vnc_port(VMDIR.parent)
VMDIR.mkdir(parents=True)
make_disk(VMDIR / f"{NAME}.vmdk", args.disk)

kind = {"nat": "nat", "hostonly": "hostonly", "bridged": "bridged"}.get(args.net, "custom")
nic = args.nic or ("e1000e" if args.os == "win11" else "vmxnet3")
vmx = {
    ".encoding": "UTF-8", "config.version": "8", "virtualHW.version": "22", "displayName": NAME,
    "guestOS": "windows11-64" if args.os == "win11" else "debian12-64",
    "firmware": "efi", "uefi.secureBoot.enabled": "FALSE",
    "numvcpus": str(args.cpus), "cpuid.coresPerSocket": str(args.cpus), "memsize": str(args.memory),
    "nvme0.present": "TRUE", "nvme0:0.present": "TRUE", "nvme0:0.fileName": f"{NAME}.vmdk",
    "ethernet0.present": "TRUE", "ethernet0.connectionType": kind, "ethernet0.virtualDev": nic,
    "ethernet0.addressType": "generated", "usb_xhci.present": "TRUE",
    "pciBridge0.present": "TRUE", "vmci0.present": "TRUE", "hpet0.present": "TRUE",
    "floppy0.present": "FALSE", "mks.enable3d": "FALSE", "tools.syncTime": "TRUE",
    "RemoteDisplay.vnc.enabled": "TRUE", "RemoteDisplay.vnc.port": str(VNC_PORT), "RemoteDisplay.vnc.keyMap": "fr",
}
if kind == "custom":
    vmx["ethernet0.vnet"] = args.net.upper().replace("VMNET", "VMnet")
for b in (4, 5, 6, 7):
    vmx |= {f"pciBridge{b}.present": "TRUE", f"pciBridge{b}.virtualDev": "pcieRootPort", f"pciBridge{b}.functions": "8"}
write_vmx(VMDIR / f"{NAME}.vmx", vmx)
print("prête (vide) :", *sorted(p.name for p in VMDIR.iterdir()), f"| {args.net} {nic} | VNC {VNC_PORT}")
