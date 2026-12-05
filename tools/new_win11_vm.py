"""Prépare une VM Windows 11 sans TPM (installation sans clic) : usage `python new_win11_vm.py <NOM> --iso <Win11.iso>`.

Étapes ensuite : vmrun start, `vnc_space.py 5971 25` (« Press any key »), attendre `checkToolsState` = running,
puis retirer VNC et l'ISO vmws-unattend.iso (elle contient le mot de passe) du vmx.
Prépare la VM : mot de passe (coffre Windows), ISO autounattend, disque, vmx, config vmws."""

import io
import secrets
import string
import subprocess
from pathlib import Path
from xml.sax.saxutils import escape

import keyring
import pycdlib

import argparse

ap = argparse.ArgumentParser(description="Crée une VM Windows 11 (fr-FR) à installation automatique")
ap.add_argument("name", help="nom de la VM, ex. W11-LAB")
ap.add_argument("--iso", required=True, help="chemin de l'ISO Windows 11 fr-FR")
ap.add_argument("--dir", default=str(Path.home() / "Documents" / "Virtual Machines"), help="dossier parent des VM")
ap.add_argument("--memory", type=int, default=4096, help="mémoire en Mo")
ap.add_argument("--cpus", type=int, default=4)
args = ap.parse_args()
NAME = args.name
VMDIR = Path(args.dir) / NAME
WIN_ISO = str(Path(args.iso).resolve())
TOOLS_ISO = r"C:\Program Files\VMware\VMware Workstation\windows.iso"
VDISK = r"C:\Program Files\VMware\VMware Workstation\vmware-vdiskmanager.exe"
VNC_PORT = 5971

if VMDIR.exists():
    raise SystemExit(f"{VMDIR} existe déjà")
VMDIR.mkdir(parents=True)

# Mot de passe de test généré ici, rangé directement dans le coffre, jamais affiché.
alphabet = string.ascii_letters + string.digits
pw = "".join(secrets.choice(alphabet) for _ in range(20)) + "!7a"
for user in ("Administrateur", "vmws"):
    keyring.set_password("vmws-mcp", f"{NAME.casefold()}|{user.casefold()}", pw)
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
   <ImageInstall><OSImage><InstallTo><DiskID>0</DiskID><PartitionID>3</PartitionID></InstallTo></OSImage></ImageInstall>
   <UserData><AcceptEula>true</AcceptEula><ProductKey><Key>VK7JG-NPHTM-C97JM-9MPGT-3V66T</Key><WillShowUI>OnError</WillShowUI></ProductKey></UserData>
   <RunSynchronous>{"".join(reg(i + 1, c) for i, c in enumerate(lab))}</RunSynchronous>
  </component>
 </settings>
 <settings pass="specialize">
  <component name="Microsoft-Windows-Shell-Setup" {PS}>
   <ComputerName>{NAME}</ComputerName><TimeZone>Romance Standard Time</TimeZone>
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

subprocess.run([VDISK, "-c", "-s", "64GB", "-a", "lsilogic", "-t", "0", str(VMDIR / f"{NAME}.vmdk")],
               check=True, capture_output=True)

vmx = {
    ".encoding": "UTF-8", "config.version": "8", "virtualHW.version": "22", "displayName": NAME,
    "guestOS": "windows11-64", "firmware": "efi", "uefi.secureBoot.enabled": "FALSE",
    "numvcpus": str(args.cpus), "cpuid.coresPerSocket": str(args.cpus), "memsize": str(args.memory),
    "nvme0.present": "TRUE", "nvme0:0.present": "TRUE", "nvme0:0.fileName": f"{NAME}.vmdk",
    "sata0.present": "TRUE",
    "sata0:0.present": "TRUE", "sata0:0.deviceType": "cdrom-image", "sata0:0.fileName": WIN_ISO,
    "sata0:1.present": "TRUE", "sata0:1.deviceType": "cdrom-image", "sata0:1.fileName": str(unattend_iso),
    "sata0:2.present": "TRUE", "sata0:2.deviceType": "cdrom-image", "sata0:2.fileName": TOOLS_ISO,
    "ethernet0.present": "TRUE", "ethernet0.connectionType": "nat", "ethernet0.virtualDev": "e1000e",
    "ethernet0.addressType": "generated", "usb_xhci.present": "TRUE", "usb.present": "TRUE",
    "pciBridge0.present": "TRUE", "vmci0.present": "TRUE", "hpet0.present": "TRUE",
    "floppy0.present": "FALSE", "mks.enable3d": "FALSE", "tools.syncTime": "TRUE",
    "RemoteDisplay.vnc.enabled": "TRUE", "RemoteDisplay.vnc.port": str(VNC_PORT), "RemoteDisplay.vnc.keyMap": "fr",
}
for b in (4, 5, 6, 7):
    vmx |= {f"pciBridge{b}.present": "TRUE", f"pciBridge{b}.virtualDev": "pcieRootPort", f"pciBridge{b}.functions": "8"}
(VMDIR / f"{NAME}.vmx").write_text("".join(f'{k} = "{v}"\n' for k, v in vmx.items()), encoding="utf-8")

cfg = Path.home() / ".vmws-mcp" / "config.toml"
cfg.parent.mkdir(exist_ok=True)
text = cfg.read_text(encoding="utf-8") if cfg.exists() else ""
if f'[vms."{NAME}"]' not in text:
    cfg.write_text(text + f'\n[vms."{NAME}"]\nuser = "Administrateur"\n', encoding="utf-8")
print("prêt :", *sorted(p.name for p in VMDIR.iterdir()))
