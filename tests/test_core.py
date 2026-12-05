"""Tests sans VM : vmrun est simulé par un faux invité en mémoire."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from vmws_mcp import guest, inventory, server, vault
from vmws_mcp.config import Config, VMSettings, load_config
from vmws_mcp.vmrun import VmrunResult, check_arg

SECRETS = {"DSRM": "S3cr3t!x"}


@pytest.fixture(autouse=True)
def fake_keyring(monkeypatch):
    store = {(vault.CRED_SERVICE, "mavm|administrateur"): "guestpw42"}
    store.update({(vault.SECRET_SERVICE, k): v for k, v in SECRETS.items()})
    monkeypatch.setattr(vault.keyring, "get_password", lambda s, k: store.get((s, k)))
    monkeypatch.setattr(vault.keyring, "set_password", lambda s, k, v: store.__setitem__((s, k), v))
    return store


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
        async def communicate(self):
            return b"Error: bad guestpw diskpw", b""

    async def fake_exec(*cmd, **kw):
        seen["cmd"] = cmd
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
