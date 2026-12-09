"""Tests sans VM : vmrun est simulé par un faux invité en mémoire."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from vmws_mcp import guest, inventory, server, vault
from vmws_mcp.config import Config, VMSettings, load_config, remove_vm_section
from vmws_mcp.vmrun import VmrunResult, check_arg

SECRETS = {"DSRM": "S3cr3t!x"}
REAL_DEFAULT_VM_DIR = inventory.default_vm_dir  # avant le remplacement par no_real_vm_dir


@pytest.fixture(autouse=True)
def fake_keyring(monkeypatch):
    store = {(vault.CRED_SERVICE, "mavm|administrateur"): "guestpw42"}
    store.update({(vault.SECRET_SERVICE, k): v for k, v in SECRETS.items()})
    monkeypatch.setattr(vault.keyring, "get_password", lambda s, k: store.get((s, k)))
    monkeypatch.setattr(vault.keyring, "set_password", lambda s, k, v: store.__setitem__((s, k), v))

    def delete(s, k):
        if store.pop((s, k), None) is None:
            raise vault.keyring.errors.PasswordDeleteError(k)

    monkeypatch.setattr(vault.keyring, "delete_password", delete)
    return store


@pytest.fixture(autouse=True)
def no_real_vm_dir(tmp_path, monkeypatch):
    """Les tests ne doivent jamais voir les vraies VM du dossier de Workstation."""
    monkeypatch.setattr(inventory, "default_vm_dir", lambda prefs=None: tmp_path / "aucun-dossier")
    monkeypatch.setenv("VMWS_CONFIG", str(tmp_path / "isole" / "config.toml"))


@pytest.fixture
def cfg(tmp_path) -> Config:
    c = Config(exchange_dir=tmp_path / "ex", clone_dir=tmp_path / "vms",
               vms={"mavm": VMSettings(user="Administrateur", protected=True)})
    c.jobs_dir.mkdir(parents=True)
    return c


def make_vm(root: Path, folder: str, guest_os: str) -> Path:
    vmx = root / folder / f"{folder}.vmx"
    vmx.parent.mkdir(parents=True)
    vmx.write_bytes(f'.encoding = "windows-1252"\ndisplayName = "{folder}"\nguestOS = "{guest_os}"\n'.encode("cp1252"))
    return vmx


# ─── inventaire ───

def test_inventory_cp1252_nbsp_and_resolve(tmp_path, cfg):
    vmx = make_vm(tmp_path, "Windows Server\xa02025", "windows2022srvnext-64")
    inv = tmp_path / "inventory.vmls"
    inv.write_bytes(('.encoding = "windows-1252"\n'
                     f'vmlist1.config = "{vmx}"\nvmlist1.DisplayName = "Windows Server\xa02025"\n'
                     'vmlist2.config = ""\nvmlist3.config = "folder3"\n').encode("cp1252"))
    vm = inventory.resolve(cfg, "windows server 2025", inv)
    assert vm.vmx == vmx and vm.is_windows
    with pytest.raises(ValueError, match="inconnue"):
        inventory.resolve(cfg, "nope", inv)
    with pytest.raises(ValueError, match="inconnue"):
        inventory.resolve(cfg, r"C:\autre\x.vmx", inv)  # un chemin hors liste est refusé


def test_clone_dir_scanned(tmp_path, cfg):
    make_vm(cfg.clone_dir, "Clone1", "debian13-64")
    vm = inventory.resolve(cfg, "clone1", tmp_path / "absent.vmls")
    assert not vm.is_windows


# ─── garde-fous ───

def test_exchange_path_guard(cfg):
    assert server._exchange_path(cfg, "a/b.txt") == (cfg.exchange_dir / "a/b.txt").resolve()
    for bad in ("../x.txt", r"C:\Windows\win.ini", ".jobs/x.json", "."):
        with pytest.raises(ValueError):
            server._exchange_path(cfg, bad)


@pytest.mark.parametrize("bad", ["", "-gp", "a\nb", "x\0"])
def test_check_arg(bad):
    with pytest.raises(ValueError):
        check_arg(bad, "test")


def test_protected(cfg):
    vm = inventory.VM("MaVM", Path("x.vmx"))
    with pytest.raises(PermissionError):
        server._guard_protected(cfg, vm, "test")


def test_secrets_substitute_redact():
    text, values = vault.substitute("pw='{{secret:DSRM}}'")
    assert text == "pw='S3cr3t!x'" and vault.redact(f"echo {text}", values) == "echo pw='***'"
    with pytest.raises(ValueError, match="set-secret ABSENT"):
        vault.substitute("{{secret:ABSENT}}")


def test_wildcard_credential(fake_keyring):
    fake_keyring[(vault.CRED_SERVICE, "*|root")] = "rootpw"
    assert vault.get_guest_password("Clone1", "root") == "rootpw"
    with pytest.raises(ValueError, match="set-credential"):
        vault.get_guest_password("Clone1", "bob")


# ─── exécution dans l'invité (faux vmrun) ───

class FakeGuest:
    """Simule vmrun : système de fichiers invité en mémoire, exécution du lanceur."""

    def __init__(self, exit_code=0, output="résultat é", hang=False):
        self.fs: dict[str, bytes] = {}
        self.calls: list[tuple] = []
        self.exit_code, self.output, self.hang = exit_code, output, hang

    async def run(self, command, *args, user=None, password=None, timeout=120, check=True, hide=None,
                  vm_password=None):
        self.calls.append((command, args, user, password))
        if command == "CopyFileFromHostToGuest":
            self.fs[args[2]] = Path(args[1]).read_bytes()
        elif command == "runProgramInGuest":
            wrapper = args[-1]
            script = wrapper.replace("-run", "")
            self.ran_script = self.fs.get(script, b"").decode("utf-8-sig")
            if self.hang:
                if "-noWait" not in args:
                    raise asyncio.TimeoutError
                return VmrunResult(0, "")
            del self.fs[script]  # le lanceur efface le script
            base = script.rsplit(".", 1)[0]
            self.fs[base + ".out"] = ("\ufeff" + self.output + " " + self.ran_script).encode("utf-8")
            self.fs[base + ".rc"] = f"{self.exit_code}\r\n".encode()
            return VmrunResult(self.exit_code, "")
        elif command == "fileExistsInGuest":
            ok = args[1] in self.fs
            return VmrunResult(0 if ok else 255, "The file exists." if ok else "The file does not exist.")
        elif command == "CopyFileFromGuestToHost":
            if args[1] not in self.fs:
                return VmrunResult(255, "Error: file not found")
            Path(args[2]).write_bytes(self.fs[args[1]])
        elif command == "deleteFileInGuest":
            self.fs.pop(args[1], None)
        return VmrunResult(0, "")


def win_vm(tmp_path) -> inventory.VM:
    return inventory.VM("MaVM", make_vm(tmp_path, "MaVM", "windows11-64"))


def test_exec_foreground_windows(tmp_path, cfg):
    fake = FakeGuest(exit_code=3)
    r = asyncio.run(guest.GuestRunner(fake, cfg).exec(
        win_vm(tmp_path), "Administrateur", "guestpw42", "Write-Output '{{secret:DSRM}}'", False, 60))
    assert r["status"] == "terminé" and r["code_retour"] == 3
    assert "résultat é" in r["sortie"] and "S3cr3t!x" not in r["sortie"] and "***" in r["sortie"]
    assert "S3cr3t!x" in fake.ran_script                  # le secret est bien arrivé dans la VM
    assert fake.fs == {}                                  # invité nettoyé
    leftovers = [p for p in cfg.jobs_dir.rglob("*") if p.suffix != ".log"]
    assert leftovers == []                                # aucun script (avec secret) resté sur l'hôte
    assert "S3cr3t!x" not in Path(r["journal"]).read_text(encoding="utf-8")
    prog = next(c for c in fake.calls if c[0] == "runProgramInGuest")[1]
    assert prog[1].endswith("powershell.exe") and prog[-2] == "-File"


def test_exec_background_then_job(tmp_path, cfg):
    fake = FakeGuest(hang=True)
    runner = guest.GuestRunner(fake, cfg)
    r = asyncio.run(runner.exec(win_vm(tmp_path), "Administrateur", "guestpw42", "Start-Sleep 999", True, 60))
    assert r["status"] == "en cours"
    job = guest.Job.load(cfg, r["job_id"])
    assert "guestpw42" not in (cfg.jobs_dir / f"{job.id}.json").read_text()
    assert asyncio.run(runner.collect(job, "guestpw42"))["status"] == "en cours"
    base = job.paths["script"].rsplit(".", 1)[0]          # la tâche se termine dans l'invité
    fake.fs[base + ".out"] = b"fini"
    fake.fs[base + ".rc"] = b"0"
    done = asyncio.run(runner.collect(job, "guestpw42"))
    assert done == {**done, "status": "terminé", "code_retour": 0, "sortie": "fini"}
    with pytest.raises(ValueError):
        guest.Job.load(cfg, job.id)                       # tâche récupérée une seule fois


def test_exec_timeout_becomes_job(tmp_path, cfg):
    r = asyncio.run(guest.GuestRunner(FakeGuest(hang=True), cfg).exec(
        win_vm(tmp_path), "Administrateur", "pw", "x", False, 1))
    assert r["status"] == "en cours" and guest.JOB_ID.match(r["job_id"])


def test_linux_wrapper(tmp_path, cfg):
    fake = FakeGuest()
    vm = inventory.VM("Debian", make_vm(tmp_path, "Debian", "debian13-64"))
    asyncio.run(guest.GuestRunner(fake, cfg).exec(vm, "root", "pw", "echo a\r\necho b", False, 60))
    assert "\r" not in fake.ran_script
    prog = next(c for c in fake.calls if c[0] == "runProgramInGuest")[1]
    assert prog[1] == "/bin/bash" and prog[2].startswith("/tmp/vmws-")


def test_job_id_validation(cfg):
    with pytest.raises(ValueError):
        guest.Job.load(cfg, "../../etc")


def test_load_config_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    c = load_config(tmp_path / "absent.toml")
    assert c.exchange_dir == (tmp_path / "vmws-exchange").resolve() and c.jobs_dir.is_dir()


def test_encrypted_vm_password(tmp_path, fake_keyring):
    vmx = make_vm(tmp_path, "Enc", "windows11-64")
    vmx.write_text(vmx.read_text() + 'encryption.keySafe = "vmware:key/..."\n')
    vm = inventory.VM("Enc", vmx)
    assert vm.encrypted
    with pytest.raises(ValueError, match="set-vm-password"):
        server._vp(vm)
    fake_keyring[(vault.VMPW_SERVICE, "enc")] = "diskpw"
    assert server._vp(vm) == "diskpw"
    assert server._vp(inventory.VM("Clair", make_vm(tmp_path, "Clair", "debian13-64"))) is None


def test_vmrun_command_line(monkeypatch, tmp_path):
    from vmws_mcp import vmrun as vr
    seen = {}

    class Proc:
        returncode, pid = 1, 0
        async def wait(self):
            return self.returncode

    async def fake_exec(*cmd, **kw):
        seen["cmd"] = cmd
        kw["stdout"].write(b"Error: bad guestpw diskpw")  # sortie écrite dans le fichier, pas un tube
        return Proc()

    monkeypatch.setattr(vr.asyncio, "create_subprocess_exec", fake_exec)
    with pytest.raises(vr.VmrunError) as e:
        asyncio.run(vr.VMRun(tmp_path / "vmrun.exe").run("start", "x.vmx", user="u", password="guestpw",
                                                          vm_password="diskpw"))
    assert seen["cmd"][1:9] == ("-T", "ws", "-vp", "diskpw", "-gu", "u", "-gp", "guestpw")
    assert "guestpw" not in str(e.value) and "diskpw" not in str(e.value)


def test_workstation_stored_vm_password(tmp_path, fake_keyring, monkeypatch):
    vmx = make_vm(tmp_path, "Auto", "windows11-64")
    vmx.write_text(vmx.read_text() + 'encryption.keySafe = "vmware:key/..."\n')
    vm = inventory.VM("Auto", vmx)

    class Cred:  # octets UTF-8 lus comme de l'UTF-16 par keyring
        password = "pw-range-par-workstation".encode("utf-8").decode("utf-16-le")

    monkeypatch.setattr(vault.keyring, "get_credential",
                        lambda target, user: Cred() if target == f"VMware Encrypted VM: {vmx}" else None)
    assert server._vp(vm) == "pw-range-par-workstation"


# ─── suppression de VM ───

def test_remove_vm_section(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('exchange_dir = "x"\n\n[vms."A"]\nuser = "root"\n\n[vms."B b"]\nuser = "Administrateur"\n'
                 'protected = true\n\n[vms."C"]\nuser = "vmws"\n', encoding="utf-8")
    assert remove_vm_section("b\xa0B", p)
    assert p.read_text(encoding="utf-8") == 'exchange_dir = "x"\n\n[vms."A"]\nuser = "root"\n\n[vms."C"]\nuser = "vmws"\n'
    assert not remove_vm_section("absente", p)


def test_forget_inventory(tmp_path):
    inv = tmp_path / "inventory.vmls"
    gone, kept = "E:\\VM\\Serveur\xa02025\\S.vmx", "E:\\VM\\Autre\\A.vmx"
    inv.write_bytes((
        '.encoding = "windows-1252"\n'
        f'vmlist1.config = "{kept}"\nvmlist1.DisplayName = "Autre"\n'
        f'vmlist2.config = "{gone}"\nvmlist2.DisplayName = "Serveur"\nvmlist2.UUID = "56 4d"\n'
        f'index0.id = "{gone}"\nindex0.field.count = "1"\n'
        f'index1.id = "{kept}"\nindex1.field.count = "1"\n'
        'index.count = "2"\n').replace("\n", "\r\n").encode("cp1252"))
    assert inventory.forget(Path(gone.upper()), inv)
    text = inv.read_bytes().decode("cp1252")
    assert 'vmlist2.config = ""\r\n' in text and "Serveur" not in text and "vmlist2.UUID" not in text
    assert f'index0.id = "{kept}"' in text and "index1." not in text and 'index.count = "1"' in text
    assert (tmp_path / "inventory.vmls.bak").read_bytes().decode("cp1252").count("Serveur") == 3
    assert not inventory.forget(Path(gone), inv)


def test_linked_clones(tmp_path, cfg):
    make_vm(cfg.clone_dir, "Parent", "windows11-64")
    child = make_vm(cfg.clone_dir, "Enfant", "windows11-64")
    # disque sparse : en-tête binaire, descripteur intégré, puis les données (fichier > 64 Ko)
    (child.parent / "Enfant-cl1.vmdk").write_bytes(
        b"KDMV" + b"\0" * 508 + b'createType="monolithicSparse"\nparentFileNameHint="..\\Parent\\Parent.vmdk"\n'
        + b"\0" * 200_000)
    make_vm(cfg.clone_dir, "Seule", "debian13-64")
    none = tmp_path / "absent.vmls"
    parent = inventory.resolve(cfg, "Parent", none)
    assert [v.name for v in inventory.linked_clones(cfg, parent, none)] == ["Enfant"]
    assert inventory.linked_clones(cfg, inventory.resolve(cfg, "Seule", none), none) == []


class FakeDelete:
    def __init__(self, running=""):
        self.running, self.calls = running, []

    async def run(self, command, *args, **kw):
        self.calls.append(command)
        if command == "list":
            return VmrunResult(0, f"Total running VMs: 1\n{self.running}")
        if command == "deleteVM":
            import shutil
            shutil.rmtree(Path(args[0]).parent)
        return VmrunResult(0, "")


@pytest.fixture
def deleting(tmp_path, cfg, monkeypatch):
    fake = FakeDelete()
    conf = tmp_path / "config.toml"
    conf.write_text('[vms."Jetable"]\nuser = "root"\n', encoding="utf-8")
    monkeypatch.setenv("VMWS_CONFIG", str(conf))
    monkeypatch.setattr(server, "_vmrun", lambda: fake)
    monkeypatch.setattr(server, "load_config", lambda: cfg)
    monkeypatch.setattr(server, "linked_clones", lambda c, v: [])
    monkeypatch.setattr(server, "forget", lambda vmx: True)
    monkeypatch.setattr(server, "_workstation_open", lambda: False)
    return fake, conf


def test_vm_delete(deleting, cfg, fake_keyring):
    fake, conf = deleting
    vmx = make_vm(cfg.clone_dir, "Jetable", "debian13-64")
    fake_keyring[(vault.CRED_SERVICE, "jetable|root")] = "pw"
    fake_keyring[(vault.CRED_SERVICE, "*|root")] = "commun"
    with pytest.raises(Exception, match="exactement"):
        asyncio.run(server.vm_delete("Jetable", "jetable"))
    fake.running = str(vmx)
    with pytest.raises(Exception, match="allumée"):
        asyncio.run(server.vm_delete("Jetable", "Jetable"))
    fake.running = ""
    out = asyncio.run(server.vm_delete("Jetable", "Jetable"))
    assert not vmx.parent.exists() and "supprimée" in out and "deleteVM" in fake.calls
    assert (vault.CRED_SERVICE, "jetable|root") not in fake_keyring
    assert fake_keyring[(vault.CRED_SERVICE, "*|root")] == "commun"  # le mot de passe commun reste
    assert "Jetable" not in conf.read_text(encoding="utf-8")


def test_vm_delete_refuses_protected_and_linked(deleting, cfg, monkeypatch):
    fake, _ = deleting
    make_vm(cfg.clone_dir, "MaVM", "windows11-64")
    with pytest.raises(Exception, match="protégée"):
        asyncio.run(server.vm_delete("MaVM", "MaVM"))
    make_vm(cfg.clone_dir, "Parent", "windows11-64")
    monkeypatch.setattr(server, "linked_clones", lambda c, v: [inventory.VM("Enfant", Path("e.vmx"))])
    with pytest.raises(Exception, match="Enfant"):
        asyncio.run(server.vm_delete("Parent", "Parent"))
    assert "deleteVM" not in fake.calls
    monkeypatch.setattr(server, "linked_clones", lambda c, v: [])
    import os
    import shutil
    vmx = make_vm(cfg.clone_dir, "Ouverte", "debian13-64")
    lck = vmx.with_name(vmx.name + ".lck")
    lck.mkdir()
    (lck / "M1.lck").write_bytes(b"uuid=1b 999999-1(vmware.exe) 1 X")  # verrou périmé : processus mort
    assert server._lock_owners(vmx) == []
    (lck / "M2.lck").write_bytes(f"uuid=1b {os.getpid()}-1(vmware.exe) 1 X".encode())  # verrou vivant
    assert server._lock_owners(vmx) == ["vmware.exe"]
    monkeypatch.setattr(server, "_close_tab", lambda name: False)
    with pytest.raises(Exception, match="onglet"):
        asyncio.run(server.vm_delete("Ouverte", "Ouverte"))
    assert "deleteVM" not in fake.calls
    monkeypatch.setattr(server, "_close_tab", lambda name: shutil.rmtree(lck) or True)
    assert "supprimée" in asyncio.run(server.vm_delete("Ouverte", "Ouverte"))


# ─── réseau et dossier des VM de Workstation ───

def test_default_vm_dir_scanned(tmp_path, cfg):
    ws = tmp_path / "ws vms"
    make_vm(ws, "ParScript", "debian13-64")
    prefs = tmp_path / "preferences.ini"
    prefs.write_bytes(f'.encoding = "UTF-8"\r\nprefvmx.defaultVMPath = "{ws}"\r\n'.encode())
    assert REAL_DEFAULT_VM_DIR(prefs) == ws
    assert REAL_DEFAULT_VM_DIR(tmp_path / "absent.ini").name == "Virtual Machines"
    vms = inventory.known_vms(cfg, tmp_path / "absent.vmls", vm_dir=ws)
    assert [v.name for v in vms] == ["ParScript"]


def test_set_network(tmp_path):
    vmx = tmp_path / "v.vmx"
    vmx.write_bytes(b'.encoding = "UTF-8"\r\nethernet0.present = "TRUE"\r\n'
                    b'ethernet0.connectionType = "nat"\r\nethernet0.virtualDev = "vmxnet3"\r\n')
    assert inventory.set_network(vmx, "VMnet2") == ("nat", "VMnet2")
    text = vmx.read_bytes()
    assert b'ethernet0.connectionType = "custom"\r\nethernet0.vnet = "VMnet2"\r\n' in text
    assert b"\n" not in text.replace(b"\r\n", b"")  # fins de ligne CRLF conservées
    assert inventory.set_network(vmx, "vmnet1") == ("VMnet2", "hostonly")
    text = vmx.read_bytes()
    assert b"vnet" not in text and text.count(b"connectionType") == 1 and b'"hostonly"' in text
    with pytest.raises(ValueError, match="pas de carte"):
        inventory.set_network(vmx, "nat", adapter=1)
    with pytest.raises(ValueError, match="inconnu"):
        inventory.set_network(vmx, "wifi")
    with pytest.raises(ValueError, match="VMnet19"):
        inventory.set_network(vmx, "VMnet42")


def test_vm_set_network_refuses_running_and_protected(deleting, cfg):
    fake, _ = deleting
    vmx = make_vm(cfg.clone_dir, "Reseau", "debian13-64")
    with vmx.open("ab") as f:
        f.write(b'ethernet0.present = "TRUE"\nethernet0.connectionType = "nat"\n')
    fake.running = str(vmx)
    with pytest.raises(Exception, match="allumée"):
        asyncio.run(server.vm_set_network("Reseau", "bridged"))
    fake.running = ""
    assert "nat → bridged" in asyncio.run(server.vm_set_network("Reseau", "bridged"))
    make_vm(cfg.clone_dir, "MaVM", "windows11-64")
    with pytest.raises(Exception, match="protégée"):
        asyncio.run(server.vm_set_network("MaVM", "nat"))


def test_pending_forget_after_workstation_closes(deleting, cfg, monkeypatch):
    fake, _ = deleting
    vmx = make_vm(cfg.clone_dir, "Tardive", "debian13-64")
    monkeypatch.setattr(server, "_workstation_open", lambda: True)
    out = asyncio.run(server.vm_delete("Tardive", "Tardive"))
    assert "une fois Workstation fermé" in out
    pending = server._pending_file()
    assert pending.read_text(encoding="utf-8").strip() == str(vmx)
    forgotten = []
    monkeypatch.setattr(server, "forget", lambda v: forgotten.append(v) or True)
    server._flush_pending_forget()  # Workstation encore ouvert : rien
    assert forgotten == [] and pending.exists()
    monkeypatch.setattr(server, "_workstation_open", lambda: False)
    server._flush_pending_forget()
    assert forgotten == [vmx] and not pending.exists()


# ─── matériel : vm_info / vm_configure ───

HW_VMX = (b'.encoding = "UTF-8"\r\ndisplayName = "Mat"\r\nguestOS = "debian12-64"\r\nfirmware = "efi"\r\n'
          b'numvcpus = "2"\r\ncpuid.coresPerSocket = "2"\r\nmemsize = "2048"\r\n'
          b'nvme0.present = "TRUE"\r\nnvme0:0.present = "TRUE"\r\nnvme0:0.fileName = "Mat.vmdk"\r\n'
          b'sata0.present = "TRUE"\r\nsata0:0.present = "TRUE"\r\nsata0:0.deviceType = "cdrom-raw"\r\n'
          b'sata0:0.fileName = "auto detect"\r\nsata0:0.startConnected = "FALSE"\r\n'
          b'ethernet0.present = "TRUE"\r\nethernet0.virtualDev = "vmxnet3"\r\nethernet0.connectionType = "nat"\r\n'
          b'ethernet0.generatedAddress = "00:0c:29:22:64:bd"\r\n')


def make_hw_vm(root):
    vmx = root / "Mat" / "Mat.vmx"
    vmx.parent.mkdir(parents=True)
    vmx.write_bytes(HW_VMX)
    (vmx.parent / "Mat.vmdk").write_bytes(b"KDMV" + b"\0" * 508 + b'# Disk DescriptorFile\nRW 41943040 SPARSE "Mat.vmdk"\n')
    return vmx


def test_hardware_and_configure(tmp_path):
    vmx = make_hw_vm(tmp_path)
    hw = inventory.hardware(vmx)
    assert hw["mémoire_mo"] == 2048 and hw["processeurs"] == 2 and hw["micrologiciel"] == "efi"
    assert hw["disques"] == [{"emplacement": "nvme0:0", "fichier": "Mat.vmdk", "taille_go": 20.0}]
    assert hw["lecteurs_cd"][0]["branché au démarrage"] is False
    assert hw["cartes_réseau"][0]["mac"] == "00:0c:29:22:64:bd"
    assert inventory.next_disk_slot(vmx) == "nvme0:1"
    done = inventory.configure(vmx, 4096, 4, "VMnet2", ("nvme0:1", "Mat-disque2.vmdk"), max_memory_mb=16384, max_cpus=8)
    assert len(done) == 4
    hw = inventory.hardware(vmx)
    assert hw["mémoire_mo"] == 4096 and hw["processeurs"] == 4 and hw["cœurs_par_socket"] == 4
    assert hw["cartes_réseau"][1] | {"mac": "?"} == {"carte": "ethernet1", "réseau": "VMnet2", "modèle": "vmxnet3",
                                                   "mac": "?", "branchée au démarrage": True}
    assert [d["emplacement"] for d in hw["disques"]] == ["nvme0:0", "nvme0:1"]
    text = vmx.read_bytes()
    assert text.count(b"memsize") == 1 and b"\n" not in text.replace(b"\r\n", b"")  # CRLF conservé
    assert inventory.next_disk_slot(vmx) == "nvme0:2"
    for kw, msg in [({"memory_mb": 1000001}, "Mémoire"), ({"memory_mb": 2050}, "Mémoire"), ({"cpus": 9}, "Processeurs"),
                    ({"add_network": "wifi"}, "inconnu"), ({}, "Rien à changer")]:
        with pytest.raises(ValueError, match=msg):
            inventory.configure(vmx, **kw, max_memory_mb=16384, max_cpus=8)


def test_vm_configure_and_info_tools(deleting, cfg, monkeypatch):
    fake, _ = deleting
    vmx = make_hw_vm(cfg.clone_dir)
    monkeypatch.setattr(server, "_host_memory_mb", lambda: 16384)
    fake.running = str(vmx)
    with pytest.raises(Exception, match="allumée"):
        asyncio.run(server.vm_configure("Mat", memory_mb=4096))
    assert asyncio.run(server.vm_info("Mat"))["état"] == "allumée"
    fake.running = ""
    assert "2048 → 4096" in asyncio.run(server.vm_configure("Mat", memory_mb=4096))
    assert asyncio.run(server.vm_info("Mat"))["mémoire_mo"] == 4096
    with vmx.open("ab") as f:
        f.write(b'encryption.keySafe = "x"\r\n')
    with pytest.raises(Exception, match="chiffrée"):
        asyncio.run(server.vm_configure("Mat", cpus=1))
    with pytest.raises(Exception, match="chiffrée"):
        asyncio.run(server.vm_set_network("Mat", "nat"))
    assert asyncio.run(server.vm_info("Mat"))["chiffrée"] is True


def test_configure_remove(tmp_path):
    vmx = make_hw_vm(tmp_path)
    kw = {"max_memory_mb": 16384, "max_cpus": 8}
    inventory.configure(vmx, add_network="hostonly", add_disk=("nvme0:1", "Mat-disque2.vmdk"), **kw)
    with pytest.raises(ValueError, match="démarrage"):
        inventory.configure(vmx, remove_disk="nvme0:0", **kw)
    with pytest.raises(ValueError, match="Pas de disque"):
        inventory.configure(vmx, remove_disk="sata0:0", **kw)  # lecteur CD, pas un disque
    with pytest.raises(ValueError, match="Pas de carte"):
        inventory.configure(vmx, remove_network=5, **kw)
    done = inventory.configure(vmx, remove_network=1, remove_disk="NVMe0:1", **kw)
    assert len(done) == 2 and "reste" in done[1]
    hw = inventory.hardware(vmx)
    assert [n["carte"] for n in hw["cartes_réseau"]] == ["ethernet0"]
    assert [d["emplacement"] for d in hw["disques"]] == ["nvme0:0"]
    text = vmx.read_bytes()
    assert b"ethernet1" not in text and b"nvme0:1" not in text and b"sata0:0.present" in text
