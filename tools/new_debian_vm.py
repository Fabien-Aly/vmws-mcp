"""Crée une VM Debian SANS interface graphique, installation sans clic (preseed) :
`python new_debian_vm.py <NOM> --iso <debian-netinst.iso> [--hostname h] [--memory 2048] [--disk 20] [--start]`.

- Mot de passe court (préférence CEO 2026-12-07) pour root et vmws : repris du coffre si le CEO l'a
  enregistré avant (`vmws-mcp set-credential "<NOM>" root`), sinon généré (8 caractères) ; jamais affiché.
- Sans bureau, garanti (2026-12-07 : sur CLONE-13.8 le choix tasksel avait été ignoré après une erreur de
  paquets et un bureau s'était installé) : tasksel n'est pas lancé, les paquets sont listés un par un,
  et la fin d'installation force `multi-user.target`.
- Écran visible par VNC pendant l'installation (port libre choisi automatiquement ; `vnc_shot.py <port> <png>`).
- Copie de l'ISO avec `preseed.cfg` + entrée GRUB automatique (EFI). Elle contient le mot de passe :
  `finish_vm.py <NOM>` (VM arrêtée) la retire du vmx et la supprime, avec VNC.
- Clavier AZERTY forcé (2026-12-07 : la console de FOG était restée en QWERTY, le preseed étant lu
  après la question du clavier) : paramètre de démarrage + /etc/default/keyboard en fin d'installation.
- Nom d'hôte Linux : lettres, chiffres, tirets (un point est interdit : CLONE-13.8 → clone-13-8).
"""

import argparse
import io
import re
from pathlib import Path

import pycdlib
from _vmtools import default_vm_dir, free_vnc_port, lab_password, make_disk, register, start_vm, wait_running, write_vmx

ap = argparse.ArgumentParser(description="Crée une VM Debian (fr-FR) sans bureau, à installation automatique")
ap.add_argument("name", help="nom de la VM dans VMware, ex. DEB-LAB")
ap.add_argument("--iso", required=True, help="ISO Debian netinst amd64")
ap.add_argument("--hostname", help="nom d'hôte Linux (lettres, chiffres, tirets) ; défaut : dérivé du nom")
ap.add_argument("--dir", default=default_vm_dir(), help="dossier parent des VM")
ap.add_argument("--memory", type=int, default=2048, help="mémoire en Mo")
ap.add_argument("--cpus", type=int, default=2)
ap.add_argument("--disk", type=int, default=20, help="taille du disque en Go")
ap.add_argument("--start", action="store_true", help="démarrer la VM tout de suite")
ap.add_argument("--user", default="vmws", help="compte utilisateur créé (sudo), en plus de root")
ap.add_argument("--net", default="nat", help="réseau de la carte 1 : nat, hostonly, bridged ou vmnetN")
ap.add_argument("--net2", help="deuxième carte réseau (ex. vmnet1) ; l'installation passe par la carte 1")
args = ap.parse_args()

NAME = args.name
HOST = (args.hostname or re.sub(r"[^a-z0-9-]+", "-", NAME.casefold())).strip("-")[:63]
if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", HOST):
    raise SystemExit(f"nom d'hôte invalide : {HOST}")
VMDIR = Path(args.dir) / NAME
SRC_ISO = str(Path(args.iso).resolve())

if VMDIR.exists():
    raise SystemExit(f"{VMDIR} existe déjà")
VNC_PORT = free_vnc_port(VMDIR.parent)
VMDIR.mkdir(parents=True)

USER = args.user
pw, generated = lab_password(NAME, ("root", USER))

PACKAGES = "openssh-server open-vm-tools sudo curl ca-certificates bash-completion less vim-tiny"
preseed = f"""d-i debian-installer/locale string fr_FR.UTF-8
d-i keyboard-configuration/xkb-keymap select fr
d-i netcfg/choose_interface select auto
d-i netcfg/link_wait_timeout string 10
d-i netcfg/get_hostname string {HOST}
d-i netcfg/get_domain string lab
d-i netcfg/hostname string {HOST}
d-i mirror/country string manual
d-i mirror/http/hostname string ftp.fr.debian.org
d-i mirror/http/directory string /debian
d-i mirror/http/proxy string
d-i passwd/root-login boolean true
d-i passwd/root-password password {pw}
d-i passwd/root-password-again password {pw}
d-i passwd/user-fullname string {USER}
d-i passwd/username string {USER}
d-i passwd/user-password password {pw}
d-i passwd/user-password-again password {pw}
d-i user-setup/allow-password-weak boolean true
d-i clock-setup/utc boolean true
d-i time/zone string Europe/Paris
d-i clock-setup/ntp boolean true
d-i partman-auto/method string regular
d-i partman-auto/choose_recipe select atomic
d-i partman-partitioning/confirm_write_new_label boolean true
d-i partman/choose_partition select finish
d-i partman/confirm boolean true
d-i partman/confirm_nooverwrite boolean true
d-i apt-setup/cdrom/set-first boolean false
d-i apt-setup/cdrom/set-next boolean false
d-i apt-setup/cdrom/set-failed boolean false
d-i apt-setup/non-free-firmware boolean true
d-i pkgsel/run_tasksel boolean false
d-i pkgsel/include string {PACKAGES}
d-i pkgsel/upgrade select full-upgrade
popularity-contest popularity-contest/participate boolean false
d-i grub-installer/only_debian boolean true
d-i grub-installer/bootdev string default
d-i grub-installer/force-efi-extra-removable boolean true
d-i preseed/late_command string in-target usermod -aG sudo {USER}; in-target systemctl set-default multi-user.target; in-target systemctl enable ssh; in-target sed -i -e 's/^XKBLAYOUT=.*/XKBLAYOUT="fr"/' -e 's/^XKBVARIANT=.*/XKBVARIANT="latin9"/' /etc/default/keyboard
d-i cdrom-detect/eject boolean true
d-i finish-install/reboot_in_progress note
"""

AUTO = (
    "set default=0\nset timeout=3\n"
    "menuentry 'Installation automatique (vmws)' {\n"
    "    set background_color=black\n"
    f"    linux    /install.amd/vmlinuz auto=true priority=critical preseed/file=/cdrom/preseed.cfg "
    f"locale=fr_FR.UTF-8 keymap=fr keyboard-configuration/xkb-keymap=fr hostname={HOST} domain=lab --- quiet\n"
    "    initrd   /install.amd/initrd.gz\n}\n"
)

iso = pycdlib.PyCdlib()
iso.open(SRC_ISO)
buf = io.BytesIO()
iso.get_file_from_iso_fp(buf, rr_path="/boot/grub/grub.cfg")
grub = buf.getvalue().decode("utf-8")
first = grub.index("menuentry ")
grub = grub[:first] + AUTO + grub[first:]
iso.rm_file(iso_path="/BOOT/GRUB/GRUB.CFG;1", rr_name="grub.cfg", joliet_path="/boot/grub/grub.cfg")
raw = grub.encode("utf-8")
iso.add_fp(io.BytesIO(raw), len(raw), "/BOOT/GRUB/GRUB.CFG;1", rr_name="grub.cfg",
           joliet_path="/boot/grub/grub.cfg")
raw = preseed.encode("utf-8")
iso.add_fp(io.BytesIO(raw), len(raw), "/PRESEED.CFG;1", rr_name="preseed.cfg", joliet_path="/preseed.cfg")
auto_iso = VMDIR / "vmws-debian-auto.iso"
iso.write(str(auto_iso))
iso.close()

make_disk(VMDIR / f"{NAME}.vmdk", args.disk)

vmx = {
    ".encoding": "UTF-8", "config.version": "8", "virtualHW.version": "22", "displayName": NAME,
    "guestOS": "debian12-64", "firmware": "efi", "uefi.secureBoot.enabled": "FALSE",
    "numvcpus": str(args.cpus), "cpuid.coresPerSocket": str(args.cpus), "memsize": str(args.memory),
    "nvme0.present": "TRUE", "nvme0:0.present": "TRUE", "nvme0:0.fileName": f"{NAME}.vmdk",
    "sata0.present": "TRUE",
    "sata0:0.present": "TRUE", "sata0:0.deviceType": "cdrom-image", "sata0:0.fileName": str(auto_iso),
    "sata0:0.startConnected": "TRUE",
    "usb_xhci.present": "TRUE",
    "pciBridge0.present": "TRUE", "vmci0.present": "TRUE", "hpet0.present": "TRUE",
    "floppy0.present": "FALSE", "tools.syncTime": "TRUE",
    "RemoteDisplay.vnc.enabled": "TRUE", "RemoteDisplay.vnc.port": str(VNC_PORT), "RemoteDisplay.vnc.keyMap": "fr",
}
for b in (4, 5, 6, 7):
    vmx |= {f"pciBridge{b}.present": "TRUE", f"pciBridge{b}.virtualDev": "pcieRootPort", f"pciBridge{b}.functions": "8"}
def nic(i, net):
    kind = {"nat": "nat", "hostonly": "hostonly", "bridged": "bridged"}.get(net, "custom")
    d = {f"ethernet{i}.present": "TRUE", f"ethernet{i}.connectionType": kind, f"ethernet{i}.virtualDev": "vmxnet3",
         f"ethernet{i}.addressType": "generated"}
    if kind == "custom":
        d[f"ethernet{i}.vnet"] = net.upper().replace("VMNET", "VMnet")
    return d
vmx |= nic(0, args.net)
if args.net2:
    vmx |= nic(1, args.net2)
VMX = VMDIR / f"{NAME}.vmx"
write_vmx(VMX, vmx)
register(NAME, "root")
print("prêt :", *sorted(p.name for p in VMDIR.iterdir()), f"| hôte : {HOST} | VNC {VNC_PORT}",
      "| mot de passe :", "généré (coffre)" if generated else "repris du coffre")
if args.start:
    start_vm(VMX)
    wait_running(VMX)
    print("démarrée : installation lancée")
