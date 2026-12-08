"""Finit une VM créée par new_win11_vm.py / new_debian_vm.py, une fois l'installation terminée :
`python finish_vm.py <NOM> [--keep-vnc] [--dir <dossier des VM>]`.

La VM doit être ARRÊTÉE (on modifie son .vmx). Le script :
- débranche tous les CD (ISO d'installation, VMware Tools) ;
- supprime les ISO générées `vmws-*.iso`, qui contiennent le mot de passe en clair ;
- retire l'accès VNC (sans mot de passe, inutile une fois les VMware Tools en marche), sauf `--keep-vnc`.
"""

import argparse
import re
import subprocess
from pathlib import Path

from _vmtools import VMRUN, default_vm_dir

ap = argparse.ArgumentParser(description="Retire ISO d'installation et VNC d'une VM installée")
ap.add_argument("name")
ap.add_argument("--dir", default=default_vm_dir())
ap.add_argument("--keep-vnc", action="store_true", help="garder l'écran VNC")
args = ap.parse_args()

vmdir = Path(args.dir) / args.name
vmx = vmdir / f"{args.name}.vmx"
if not vmx.is_file():
    raise SystemExit(f"introuvable : {vmx}")
running = subprocess.run([VMRUN, "-T", "ws", "list"], capture_output=True, text=True).stdout
if str(vmx).casefold() in running.casefold():
    raise SystemExit("la VM tourne : arrête-la d'abord (vm_stop), puis relance ce script")

lines = vmx.read_text(encoding="utf-8").splitlines()
cd_devices = {m.group(1) for line in lines
              if (m := re.match(r'(\w+\d*:\d+)\.deviceType\s*=\s*"cdrom-image"', line))}
out = []
for line in lines:
    key = line.split("=", 1)[0].strip()
    dev = key.rsplit(".", 1)[0]
    if dev in cd_devices and key.endswith((".fileName", ".startConnected", ".deviceType")):
        continue  # les CD restent présents, en lecteur physique « auto detect », débranchés
    if key.startswith("RemoteDisplay.vnc.") and not args.keep_vnc:
        continue
    out.append(line)
for dev in sorted(cd_devices):
    out += [f'{dev}.deviceType = "cdrom-raw"', f'{dev}.fileName = "auto detect"', f'{dev}.startConnected = "FALSE"']
vmx.write_text("\n".join(out) + "\n", encoding="utf-8")

removed = []
for iso in vmdir.glob("vmws-*.iso"):
    iso.unlink()
    removed.append(iso.name)
print(f"{args.name} : {len(cd_devices)} CD débranché(s), ISO supprimées : {', '.join(removed) or 'aucune'}",
      "| VNC conservé" if args.keep_vnc else "| VNC retiré")
