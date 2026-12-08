"""Crée une VM Windows 11 sans TPM, ou Windows Server, installation sans clic :
`python new_win11_vm.py <NOM> --iso <Win11.iso> [--memory 4096] [--disk 60] [--start]`
`python new_win11_vm.py <NOM> --iso <Server.iso> --server standard|datacenter [--core] [--start]`.

- Windows Server : l'édition est cherchée dans le install.wim de l'ISO ; clé générique KMS (GVLK) publique,
  qui installe sans activer (lab).

- Mot de passe court (préférence CEO 2026-12-07) : repris du coffre si le CEO l'a enregistré avant
  (`vmws-mcp set-credential "<NOM>" Administrateur`), sinon généré (8 caractères) ; jamais affiché.
  Politique de mot de passe simple dans la VM : ni complexité, ni longueur minimale, ni expiration.
- `--start` : démarre la VM et appuie lui-même sur Espace (« Press any key to boot from CD »).
- Écran visible par VNC (port libre choisi automatiquement ; `vnc_shot.py <port> <png>`).
- Fin d'installation : `finish_vm.py <NOM>` (VM arrêtée) retire l'ISO autounattend (mot de passe) et VNC."""

import argparse
import io
import re
import struct
from pathlib import Path
from xml.sax.saxutils import escape

import pycdlib
from _vmtools import WS_DIR, default_vm_dir, free_vnc_port, lab_password, make_disk, press_space, register, start_vm, wait_running, write_vmx

ap = argparse.ArgumentParser(description="Crée une VM Windows 11 (fr-FR) à installation automatique")
ap.add_argument("name", help="nom de la VM, ex. W11-LAB")
ap.add_argument("--iso", required=True, help="chemin de l'ISO Windows 11 fr-FR")
ap.add_argument("--dir", default=default_vm_dir(), help="dossier parent des VM")
ap.add_argument("--memory", type=int, default=4096, help="mémoire en Mo")
ap.add_argument("--cpus", type=int, default=4)
ap.add_argument("--disk", type=int, default=64, help="taille du disque en Go")
ap.add_argument("--start", action="store_true", help="démarrer et passer « Press any key » tout seul")
ap.add_argument("--computer-name", help="nom d'ordinateur Windows (15 caractères max) ; défaut : nom de la VM")
ap.add_argument("--server", choices=["standard", "datacenter"], help="ISO Windows Server : édition à installer")
ap.add_argument("--core", action="store_true", help="Windows Server sans interface graphique (Server Core)")
ap.add_argument("--net", default="nat", help="réseau : nat, hostonly, bridged ou vmnetN")
args = ap.parse_args()
NAME = args.name
VMDIR = Path(args.dir) / NAME
WIN_ISO = str(Path(args.iso).resolve())
TOOLS_ISO = str(WS_DIR / "windows.iso")
CNAME = args.computer_name or NAME
if len(CNAME) > 15 or " " in CNAME:
    raise SystemExit("nom trop long pour un nom d'ordinateur Windows (15 caractères maximum)")
if VMDIR.exists():
    raise SystemExit(f"{VMDIR} existe déjà")

# Clés génériques KMS (GVLK) publiées par Microsoft : installent sans activer.
GVLK = {("2025", "standard"): "TVRH6-WHNXV-R9WG3-9XRFY-MY832", ("2025", "datacenter"): "D764K-2NDRG-47T6Q-P8T8W-YP6DF",
        ("2022", "standard"): "VDYBN-27WPP-V4HQT-9VMD4-VMK7H", ("2022", "datacenter"): "WX4NM-KYWYW-QJJR4-XV3QB-6VM33",
        ("2019", "standard"): "N69G4-B89J2-4G8F4-WWYCC-J464C", ("2019", "datacenter"): "WMDGN-G9PQG-XVVXX-R3X43-63DFG"}


def server_image(iso_path: str, edition: str, core: bool) -> tuple[int, str]:
    """Index de l'image dans sources/install.wim (lu dans l'ISO sans l'extraire) et version (2019/2022/2025)."""
    iso = pycdlib.PyCdlib()
    iso.open(iso_path)
    try:
        with iso.open_file_from_iso(udf_path="/sources/install.wim") as f:
            hdr = f.read(208)
            if hdr[:5] != b"MSWIM":
                raise SystemExit("install.wim illisible (install.esd non géré)")
            size, off = int.from_bytes(hdr[0x48:0x4F], "little"), struct.unpack_from("<Q", hdr, 0x50)[0]
            f.seek(off)
            xml = f.read(size).decode("utf-16-le", errors="replace")
    finally:
        iso.close()
    want_id = "ServerStandard" if edition == "standard" else "ServerDatacenter"
    want_type = "Server Core" if core else "Server"
    for index, body in re.findall(r'<IMAGE INDEX="(\d+)">(.*?)</IMAGE>', xml, re.S):
        eid = re.search(r"<EDITIONID>(.*?)</EDITIONID>", body)
        itype = re.search(r"<INSTALLATIONTYPE>(.*?)</INSTALLATIONTYPE>", body)
        name = re.search(r"<NAME>(.*?)</NAME>", body)
        if eid and itype and eid[1] == want_id and itype[1] == want_type:
            ver = re.search(r"20\d\d", name[1] if name else "")
            return int(index), ver[0] if ver else ""
    raise SystemExit(f"aucune image {want_id} / {want_type} dans l'ISO")


if args.server:
    IMAGE_INDEX, VERSION = server_image(WIN_ISO, args.server, args.core)
    KEY = GVLK.get((VERSION, args.server))
    if not KEY:
        raise SystemExit(f"pas de clé générique connue pour Windows Server {VERSION} {args.server}")
    print(f"Windows Server {VERSION} {args.server}{' Core' if args.core else ''} : image n°{IMAGE_INDEX}")
VNC_PORT = free_vnc_port(VMDIR.parent)
VMDIR.mkdir(parents=True)

pw, generated = lab_password(NAME, ("Administrateur", "vmws"))
P = escape(pw)

PS = 'publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS" processorArchitecture="amd64"'
INTL = f"""<component name="Microsoft-Windows-International-Core{{pe}}" {PS}>
   {{ui}}<InputLocale>040c:0000040c</InputLocale><SystemLocale>fr-FR</SystemLocale>
   <UILanguage>fr-FR</UILanguage><UserLocale>fr-FR</UserLocale>
  </component>"""

def reg(order, cmd):
    return (f'<RunSynchronousCommand wcm:action="add"><Order>{order}</Order>'
            f"<Path>{escape(cmd)}</Path></RunSynchronousCommand>")

lab = [f"reg add HKLM\\SYSTEM\\Setup\\LabConfig /v {v} /t REG_DWORD /d 1 /f"
       for v in ("BypassTPMCheck", "BypassSecureBootCheck", "BypassRAMCheck")]
if args.server:  # pas de contrôle TPM sur Server ; l'image est choisie par son index
    INSTALL_FROM = ('<InstallFrom><MetaData wcm:action="add"><Key>/IMAGE/INDEX</Key>'
                    f"<Value>{IMAGE_INDEX}</Value></MetaData></InstallFrom>")
    RUN_PE = ""
else:
    KEY = "VK7JG-NPHTM-C97JM-9MPGT-3V66T"  # clé générique Windows 11 Pro (installation seulement)
    INSTALL_FROM = ""
    RUN_PE = f'<RunSynchronous>{"".join(reg(i + 1, c) for i, c in enumerate(lab))}</RunSynchronous>'

unattend = f"""<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
 <settings pass="windowsPE">
  {INTL.format(pe="-WinPE", ui="<SetupUILanguage><UILanguage>fr-FR</UILanguage></SetupUILanguage>")}
  <component name="Microsoft-Windows-Setup" {PS}>
   <DiskConfiguration>
    <Disk wcm:action="add"><DiskID>0</DiskID><WillWipeDisk>true</WillWipeDisk>
     <CreatePartitions>
      <CreatePartition wcm:action="add"><Order>1</Order><Type>EFI</Type><Size>300</Size></CreatePartition>
      <CreatePartition wcm:action="add"><Order>2</Order><Type>MSR</Type><Size>16</Size></CreatePartition>
      <CreatePartition wcm:action="add"><Order>3</Order><Type>Primary</Type><Extend>true</Extend></CreatePartition>
     </CreatePartitions>
     <ModifyPartitions>
      <ModifyPartition wcm:action="add"><Order>1</Order><PartitionID>1</PartitionID><Format>FAT32</Format><Label>System</Label></ModifyPartition>
      <ModifyPartition wcm:action="add"><Order>2</Order><PartitionID>2</PartitionID></ModifyPartition>
      <ModifyPartition wcm:action="add"><Order>3</Order><PartitionID>3</PartitionID><Format>NTFS</Format><Label>Windows</Label><Letter>C</Letter></ModifyPartition>
     </ModifyPartitions>
    </Disk>
   </DiskConfiguration>
   <ImageInstall><OSImage>{INSTALL_FROM}<InstallTo><DiskID>0</DiskID><PartitionID>3</PartitionID></InstallTo></OSImage></ImageInstall>
   <UserData><AcceptEula>true</AcceptEula><ProductKey><Key>{KEY}</Key><WillShowUI>OnError</WillShowUI></ProductKey></UserData>
   {RUN_PE}
  </component>
 </settings>
 <settings pass="specialize">
  <component name="Microsoft-Windows-Shell-Setup" {PS}>
   <ComputerName>{CNAME}</ComputerName><TimeZone>Romance Standard Time</TimeZone>
  </component>
  <component name="Microsoft-Windows-Deployment" {PS}>
   <RunSynchronous>{reg(1, "reg add HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\OOBE /v BypassNRO /t REG_DWORD /d 1 /f")}</RunSynchronous>
  </component>
 </settings>
 <settings pass="oobeSystem">
  {INTL.format(pe="", ui="")}
  <component name="Microsoft-Windows-Shell-Setup" {PS}>
   <OOBE><HideEULAPage>true</HideEULAPage><HideOEMRegistrationScreen>true</HideOEMRegistrationScreen>
    <HideOnlineAccountScreens>true</HideOnlineAccountScreens><HideWirelessSetupInOOBE>true</HideWirelessSetupInOOBE>
    <HideLocalAccountScreen>true</HideLocalAccountScreen><ProtectYourPC>3</ProtectYourPC></OOBE>
   <UserAccounts>
    <AdministratorPassword><Value>{P}</Value><PlainText>true</PlainText></AdministratorPassword>
    <LocalAccounts><LocalAccount wcm:action="add"><Name>vmws</Name><Group>Administrateurs</Group>
     <Password><Value>{P}</Value><PlainText>true</PlainText></Password></LocalAccount></LocalAccounts>
   </UserAccounts>
   <AutoLogon><Enabled>true</Enabled><Username>vmws</Username><LogonCount>1</LogonCount>
    <Password><Value>{P}</Value><PlainText>true</PlainText></Password></AutoLogon>
   <FirstLogonCommands>
    <SynchronousCommand wcm:action="add"><Order>1</Order>
     <CommandLine>powershell -NoProfile -ExecutionPolicy Bypass -Command "foreach($d in Get-PSDrive -PSProvider FileSystem){{$s=Join-Path $d.Root 'vmws-firstlogon.ps1'; if(Test-Path $s){{&amp; $s; break}}}}"</CommandLine>
    </SynchronousCommand>
   </FirstLogonCommands>
  </component>
 </settings>
</unattend>
"""

firstlogon = r"""Start-Transcript -Path C:\Windows\Temp\vmws-firstlogon.log
# Administrateur intégré (SID -500) : pas filtré par l'UAC, c'est le compte utilisé par vmrun
Get-LocalUser | Where-Object { $_.SID.Value -like '*-500' } | Enable-LocalUser
# Politique de mot de passe simple (lab) : ni complexité, ni longueur minimale, ni expiration
net accounts /maxpwage:unlimited /minpwlen:0
$inf = Join-Path $env:TEMP 'pwpol.inf'
secedit /export /cfg $inf /areas SECURITYPOLICY | Out-Null
(Get-Content $inf) -replace 'PasswordComplexity\s*=\s*1', 'PasswordComplexity = 0' | Set-Content $inf
secedit /configure /db (Join-Path $env:TEMP 'pwpol.sdb') /cfg $inf /areas SECURITYPOLICY | Out-Null
Get-LocalUser | Where-Object Enabled | Set-LocalUser -PasswordNeverExpires $true
# VMware Tools (CD monté par le vmx)
# Workstation 26 : le CD ne contient que setup.exe (setup64.exe sur les versions plus anciennes)
$setup = foreach ($d in Get-PSDrive -PSProvider FileSystem) {
    # le CD des Tools (reconnu à VMwareToolsUpgrader.exe), pas l'ISO Windows qui a aussi un setup.exe
    if (Test-Path (Join-Path $d.Root 'VMwareToolsUpgrader.exe')) {
        foreach ($n in 'setup64.exe', 'setup.exe') { $f = Join-Path $d.Root $n; if (Test-Path $f) { $f } }
    }
}
$setup = $setup | Select-Object -First 1
if ($setup) { $p = Start-Process -FilePath $setup -ArgumentList '/S /v "/qn REBOOT=R"' -Wait -PassThru; "VMware Tools : code $($p.ExitCode)" } else { 'installeur des VMware Tools introuvable' }
# Pas d'ouverture de session automatique persistante
$wl = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
Set-ItemProperty $wl -Name AutoAdminLogon -Value 0
Remove-ItemProperty $wl -Name DefaultPassword -ErrorAction SilentlyContinue
Stop-Transcript
Restart-Computer -Force
"""

iso = pycdlib.PyCdlib()
iso.new(interchange_level=3, joliet=3, vol_ident="VMWSUNATTEND")
for fname, data in (("AUTOUNATTEND.XML", unattend), ("VMWS-FIRSTLOGON.PS1", firstlogon)):
    raw = data.encode("utf-8")
    iso.add_fp(io.BytesIO(raw), len(raw), f"/{fname.replace('-', '_')};1", joliet_path=f"/{fname.lower()}")
unattend_iso = VMDIR / "vmws-unattend.iso"
iso.write(str(unattend_iso))
iso.close()

make_disk(VMDIR / f"{NAME}.vmdk", args.disk)

vmx = {
    ".encoding": "UTF-8", "config.version": "8", "virtualHW.version": "22", "displayName": NAME,
    "guestOS": "windows2022srvnext-64" if args.server else "windows11-64", "firmware": "efi", "uefi.secureBoot.enabled": "FALSE",
    "numvcpus": str(args.cpus), "cpuid.coresPerSocket": str(args.cpus), "memsize": str(args.memory),
    "nvme0.present": "TRUE", "nvme0:0.present": "TRUE", "nvme0:0.fileName": f"{NAME}.vmdk",
    "sata0.present": "TRUE",
    "sata0:0.present": "TRUE", "sata0:0.deviceType": "cdrom-image", "sata0:0.fileName": WIN_ISO,
    "sata0:1.present": "TRUE", "sata0:1.deviceType": "cdrom-image", "sata0:1.fileName": str(unattend_iso),
    "sata0:2.present": "TRUE", "sata0:2.deviceType": "cdrom-image", "sata0:2.fileName": TOOLS_ISO,
    "ethernet0.present": "TRUE", "ethernet0.virtualDev": "e1000e",
    "ethernet0.addressType": "generated", "usb_xhci.present": "TRUE", "usb.present": "TRUE",
    "pciBridge0.present": "TRUE", "vmci0.present": "TRUE", "hpet0.present": "TRUE",
    "floppy0.present": "FALSE", "mks.enable3d": "FALSE", "tools.syncTime": "TRUE",
    "RemoteDisplay.vnc.enabled": "TRUE", "RemoteDisplay.vnc.port": str(VNC_PORT), "RemoteDisplay.vnc.keyMap": "fr",
}
if args.net.lower().startswith("vmnet"):
    vmx |= {"ethernet0.connectionType": "custom", "ethernet0.vnet": args.net.upper().replace("VMNET", "VMnet")}
else:
    vmx["ethernet0.connectionType"] = args.net
for b in (4, 5, 6, 7):
    vmx |= {f"pciBridge{b}.present": "TRUE", f"pciBridge{b}.virtualDev": "pcieRootPort", f"pciBridge{b}.functions": "8"}
VMX = VMDIR / f"{NAME}.vmx"
write_vmx(VMX, vmx)
register(NAME, "Administrateur")
print("prêt :", *sorted(p.name for p in VMDIR.iterdir()), f"| VNC {VNC_PORT}",
      "| mot de passe :", "généré (coffre)" if generated else "repris du coffre")
if args.start:
    start_vm(VMX)
    wait_running(VMX)
    press_space(VNC_PORT, 30)  # « Press any key to boot from CD or DVD »
    print("démarrée : installation lancée")
