"""Configuration locale (jamais de mot de passe ici : ils vont dans le Gestionnaire d'identification).

Fichier : %USERPROFILE%\\.vmws-mcp\\config.toml (ou chemin dans VMWS_CONFIG).

    exchange_dir = "C:/Users/moi/vmws-exchange"   # seul dossier de l'hôte lisible/écrivable par les outils
    clone_dir = "C:/Users/moi/Documents/Virtual Machines"

    [vms."DC01"]
    user = "Administrateur"   # compte invité par défaut pour cette VM
    protected = true          # interdit snapshot_revert / snapshot_delete
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


def norm_name(name: str) -> str:
    """Nom de VM comparable : espaces insécables et casse ignorés."""
    return " ".join(name.replace("\xa0", " ").split()).casefold()


@dataclass
class VMSettings:
    user: str | None = None
    protected: bool = False


@dataclass
class Config:
    exchange_dir: Path
    clone_dir: Path
    vms: dict[str, VMSettings] = field(default_factory=dict)

    def vm(self, name: str) -> VMSettings:
        return self.vms.get(norm_name(name), VMSettings())

    @property
    def jobs_dir(self) -> Path:
        return self.exchange_dir / ".jobs"


def config_path() -> Path:
    env = os.environ.get("VMWS_CONFIG")
    return Path(env) if env else Path.home() / ".vmws-mcp" / "config.toml"


def load_config(path: Path | None = None) -> Config:
    path = path or config_path()
    data: dict = {}
    if path.is_file():
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    home = Path.home()
    cfg = Config(
        exchange_dir=Path(data.get("exchange_dir") or home / "vmws-exchange").resolve(),
        clone_dir=Path(data.get("clone_dir") or home / "Documents" / "Virtual Machines").resolve(),
    )
    for name, vals in (data.get("vms") or {}).items():
        cfg.vms[norm_name(name)] = VMSettings(
            user=vals.get("user"), protected=bool(vals.get("protected", False))
        )
    cfg.jobs_dir.mkdir(parents=True, exist_ok=True)
    return cfg
