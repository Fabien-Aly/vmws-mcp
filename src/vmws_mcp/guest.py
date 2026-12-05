"""Exécution de scripts dans la VM avec sortie et code de retour (vmrun ne les renvoie pas).

Principe : le script et un petit lanceur sont copiés dans le dossier temporaire de l'invité ;
le lanceur redirige toute la sortie dans un fichier .out, écrit le code de retour dans .rc
puis efface le script (qui peut contenir des secrets). Le serveur rapatrie .out et .rc.
Une tâche longue (installation d'AD…) tourne en arrière-plan et se suit avec guest_job.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets as _rand
import shutil
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import Config
from .inventory import VM
from .vault import PLACEHOLDER, redact, substitute
from .vmrun import VMRun

JOB_ID = re.compile(r"^[0-9a-f]{12}$")
MAX_OUTPUT = 30_000
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"

PS_WRAPPER = """$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
$global:LASTEXITCODE = 0
$code = 0
try {{
    & '{script}' *>&1 | Out-File -FilePath '{out}' -Encoding utf8 -Width 4096
    if ($LASTEXITCODE) {{ $code = $LASTEXITCODE }}
}} catch {{
    ($_ | Out-String) | Out-File -FilePath '{out}' -Encoding utf8 -Append
    $code = 1
}} finally {{
    Remove-Item -LiteralPath '{script}' -Force -ErrorAction SilentlyContinue
}}
Set-Content -LiteralPath '{rc}' -Value $code -Encoding ascii
exit $code
"""

SH_WRAPPER = """#!/bin/bash
bash '{script}' > '{out}' 2>&1
rc=$?
rm -f '{script}'
echo "$rc" > '{rc}'
exit "$rc"
"""


@dataclass
class Job:
    id: str
    vm_name: str
    vmx: str
    windows: bool
    user: str
    secret_names: list[str]
    created: float

    @property
    def paths(self) -> dict[str, str]:
        if self.windows:
            base = rf"C:\Windows\Temp\vmws-{self.id}"
            return {"script": base + ".ps1", "wrapper": base + "-run.ps1", "out": base + ".out", "rc": base + ".rc"}
        base = f"/tmp/vmws-{self.id}"
        return {"script": base + ".sh", "wrapper": base + "-run.sh", "out": base + ".out", "rc": base + ".rc"}

    def save(self, cfg: Config) -> None:
        (cfg.jobs_dir / f"{self.id}.json").write_text(json.dumps(asdict(self)), encoding="utf-8")

    @classmethod
    def load(cls, cfg: Config, job_id: str) -> "Job":
        if not JOB_ID.match(job_id):
            raise ValueError(f"Identifiant de tâche invalide : {job_id!r}")
        f = cfg.jobs_dir / f"{job_id}.json"
        if not f.is_file():
            raise ValueError(f"Tâche {job_id} inconnue (déjà récupérée ou jamais lancée)")
        return cls(**json.loads(f.read_text(encoding="utf-8")))


def _secret_values(names: list[str]) -> list[str]:
    _, values = substitute("".join(f"{{{{secret:{n}}}}}" for n in names))
    return values


def _truncate(text: str) -> str:
    if len(text) <= MAX_OUTPUT:
        return text
    cut = len(text) - MAX_OUTPUT
    return text[:5_000] + f"\n…[{cut} caractères coupés, sortie complète dans le journal]…\n" + text[-(MAX_OUTPUT - 5_000):]


class GuestRunner:
    def __init__(self, vmrun: VMRun, cfg: Config):
        self.vmrun = vmrun
        self.cfg = cfg

    async def exec(self, vm: VM, user: str, password: str, script: str, background: bool, timeout: float,
                   vm_password: str | None = None) -> dict:
        windows = vm.is_windows
        text, hide = substitute(script)
        hide.append(password)
        job = Job(
            id=_rand.token_hex(6), vm_name=vm.name, vmx=str(vm.vmx), windows=windows, user=user,
            secret_names=sorted(set(PLACEHOLDER.findall(script))), created=time.time(),
        )
        p = job.paths
        tmp = Path(tempfile.mkdtemp(dir=self.cfg.jobs_dir))
        try:
            local_script, local_wrapper = tmp / "script", tmp / "wrapper"
            if windows:
                local_script.write_text(text, encoding="utf-8-sig")
                local_wrapper.write_text(PS_WRAPPER.format(**p), encoding="ascii")
            else:
                local_script.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))
                local_wrapper.write_bytes(SH_WRAPPER.format(**p).encode("ascii"))
            for src, dst in ((local_script, p["script"]), (local_wrapper, p["wrapper"])):
                await self.vmrun.run("CopyFileFromHostToGuest", job.vmx, str(src), dst,
                                     user=user, password=password, hide=hide, vm_password=vm_password)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)  # le script peut contenir des secrets
        job.save(self.cfg)

        program = [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", p["wrapper"]] \
            if windows else ["/bin/bash", p["wrapper"]]
        flags = ["-noWait"] if background else []
        try:
            launched = await self.vmrun.run("runProgramInGuest", job.vmx, *flags, *program, user=user,
                                            password=password, timeout=None if background else timeout,
                                            check=False, hide=hide, vm_password=vm_password)
        except asyncio.TimeoutError:
            return {"job_id": job.id, "status": "en cours",
                    "note": f"Toujours en cours après {timeout:.0f} s : suis-la avec guest_job."}
        if background:
            if launched.code != 0:
                await self._cleanup(job, password, hide, vm_password)
                raise RuntimeError(f"Lancement impossible : {launched.output}")
            return {"job_id": job.id, "status": "en cours", "note": "Suis la tâche avec guest_job."}
        result = await self.collect(job, password, vm_password)
        if result["status"] != "terminé":
            # le lanceur n'a jamais écrit .rc : il n'a pas démarré
            await self._cleanup(job, password, hide, vm_password)
            raise RuntimeError(f"Le script n'a pas pu s'exécuter dans la VM : {launched.output}")
        return result

    async def collect(self, job: Job, password: str, vm_password: str | None = None) -> dict:
        p = job.paths
        hide = [password, *_secret_values(job.secret_names)]
        run = lambda *a, **k: self.vmrun.run(*a, user=job.user, password=password, hide=hide,
                                             vm_password=vm_password, **k)
        done = await run("fileExistsInGuest", job.vmx, p["rc"], check=False)
        finished = done.code == 0 and "not exist" not in done.output.lower()
        tmp = Path(tempfile.mkdtemp(dir=self.cfg.jobs_dir))
        try:
            out_file, rc_file = tmp / "out", tmp / "rc"
            got_out = (await run("CopyFileFromGuestToHost", job.vmx, p["out"], str(out_file), check=False)).code == 0
            output = out_file.read_bytes().decode("utf-8-sig", errors="replace") if got_out and out_file.exists() else ""
            output = redact(output.replace("\r\n", "\n"), hide)
            if not finished:
                return {"job_id": job.id, "status": "en cours", "sortie_partielle": _truncate(output[-4_000:])}
            await run("CopyFileFromGuestToHost", job.vmx, p["rc"], str(rc_file))
            code = int(rc_file.read_text(encoding="ascii", errors="replace").strip() or 1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        log = self.cfg.jobs_dir / f"{job.id}.log"
        log.write_text(output, encoding="utf-8")
        await self._cleanup(job, password, hide, vm_password)
        (self.cfg.jobs_dir / f"{job.id}.json").unlink(missing_ok=True)
        return {"job_id": job.id, "status": "terminé", "code_retour": code, "sortie": _truncate(output),
                "journal": str(log)}

    async def _cleanup(self, job: Job, password: str, hide: list[str], vm_password: str | None = None) -> None:
        for path in job.paths.values():
            await self.vmrun.run("deleteFileInGuest", job.vmx, path, user=job.user, password=password,
                                 check=False, hide=hide, vm_password=vm_password)
