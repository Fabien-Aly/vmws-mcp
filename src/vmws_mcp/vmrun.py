"""Appel de vmrun.exe : liste d'arguments (jamais de shell), délai borné, sorties masquées."""

from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
import winreg
from dataclasses import dataclass
from pathlib import Path

from .vault import redact


class VmrunError(RuntimeError):
    pass


@dataclass
class VmrunResult:
    code: int
    output: str


def find_vmrun() -> Path:
    candidates: list[Path] = []
    if env := os.environ.get("VMRUN_PATH"):
        candidates.append(Path(env))
    for key in (r"SOFTWARE\WOW6432Node\VMware, Inc.\VMware Workstation", r"SOFTWARE\VMware, Inc.\VMware Workstation"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                candidates.append(Path(winreg.QueryValueEx(k, "InstallPath")[0]) / "vmrun.exe")
        except OSError:
            pass
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
        if base:
            candidates.append(Path(base) / "VMware" / "VMware Workstation" / "vmrun.exe")
    for c in candidates:
        if c.is_file():
            return c
    raise VmrunError("vmrun.exe introuvable : installe VMware Workstation Pro ou définis VMRUN_PATH")


def check_arg(value: str, what: str) -> str:
    """Refuse ce que vmrun prendrait pour une option, et les caractères de contrôle."""
    if not value or value.startswith("-") or any(c in value for c in "\0\r\n"):
        raise ValueError(f"{what} invalide : {value!r}")
    return value


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


class VMRun:
    def __init__(self, path: Path | None = None):
        self.path = path or find_vmrun()

    async def run(
        self,
        command: str,
        *args: str,
        user: str | None = None,
        password: str | None = None,
        timeout: float | None = 120,
        check: bool = True,
        hide: list[str] | None = None,
        vm_password: str | None = None,
    ) -> VmrunResult:
        cmd = [str(self.path), "-T", "ws"]
        if vm_password:
            cmd += ["-vp", vm_password]
        if user:
            cmd += ["-gu", user, "-gp", password or ""]
        cmd += [command, *args]
        hide = [*(hide or []), *(p for p in (password, vm_password) if p)]
        # Sortie dans un fichier, pas un tube : `vmrun start` lance l'interface Workstation, qui hérite
        # du tube et le garderait ouvert jusqu'à sa fermeture (communicate() bloquait alors 120 s).
        with tempfile.TemporaryFile() as out_file:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=out_file,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            try:
                await asyncio.wait_for(proc.wait(), timeout)
            except asyncio.TimeoutError:
                # Uniquement vmrun : jamais /T, qui tuerait aussi l'interface Workstation qu'il a lancée.
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/F"], capture_output=True)
                await proc.wait()
                raise
            out_file.seek(0)
            out = out_file.read()
        text = redact(_decode(out).strip(), hide)
        if check and proc.returncode != 0:
            raise VmrunError(f"vmrun {command} a échoué : {text or f'code {proc.returncode}'}")
        return VmrunResult(proc.returncode or 0, text)
