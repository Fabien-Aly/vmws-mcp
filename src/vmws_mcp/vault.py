"""Mots de passe invités et secrets de scripts, dans le Gestionnaire d'identification Windows.

Ils sont saisis par l'utilisateur (`vmws-mcp set-credential` / `set-secret`), jamais par l'IA,
et ne sortent jamais du serveur : toute sortie est masquée avant d'être renvoyée.
"""

from __future__ import annotations

import re

import keyring
import keyring.errors

CRED_SERVICE = "vmws-mcp"
SECRET_SERVICE = "vmws-mcp-secret"
PLACEHOLDER = re.compile(r"\{\{secret:([A-Za-z0-9_.-]+)\}\}")
SECRET_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


def _cred_key(vm_name: str, user: str) -> str:
    return f"{vm_name.casefold()}|{user.casefold()}"


def set_guest_password(vm_name: str, user: str, password: str) -> None:
    keyring.set_password(CRED_SERVICE, _cred_key(vm_name, user), password)


def get_guest_password(vm_name: str, user: str) -> str:
    """Mot de passe propre à la VM, sinon celui enregistré pour toutes les VM (« * »)."""
    pw = keyring.get_password(CRED_SERVICE, _cred_key(vm_name, user))
    if pw is None:
        pw = keyring.get_password(CRED_SERVICE, _cred_key("*", user))
    if pw is None:
        raise ValueError(
            f"Aucun mot de passe enregistré pour « {user} » sur la VM « {vm_name} ». "
            f'L\'utilisateur doit lancer dans un terminal : vmws-mcp set-credential "{vm_name}" "{user}"'
        )
    return pw


VMPW_SERVICE = "vmws-mcp-vm"


def set_vm_password(vm_name: str, password: str) -> None:
    keyring.set_password(VMPW_SERVICE, vm_name.casefold(), password)


WORKSTATION_TARGET = "VMware Encrypted VM: {vmx}"


def _workstation_blob(decoded: str) -> str:
    """Workstation range le mot de passe en octets UTF-8 ; keyring les lit comme de l'UTF-16."""
    try:
        return decoded.encode("utf-16-le", "surrogatepass").decode("utf-8").rstrip("\0")
    except UnicodeDecodeError:
        return decoded


def get_vm_password(vm_name: str, vmx: str | None = None) -> str:
    """Mot de passe de chiffrement : celui enregistré via vmws, sinon celui que Workstation a rangé
    lui-même dans le Gestionnaire d'identification à la création de la VM (« VMware Encrypted VM: <vmx> »)."""
    pw = keyring.get_password(VMPW_SERVICE, vm_name.casefold())
    if pw is None and vmx:
        cred = keyring.get_credential(WORKSTATION_TARGET.format(vmx=vmx), None)
        pw = _workstation_blob(cred.password) if cred else None
    if pw is None:
        raise ValueError(
            f"La VM « {vm_name} » est chiffrée. L'utilisateur doit enregistrer son mot de passe de chiffrement : "
            f'vmws-mcp set-vm-password "{vm_name}"'
        )
    return pw


def _delete(service: str, key: str) -> bool:
    try:
        keyring.delete_password(service, key)
        return True
    except keyring.errors.PasswordDeleteError:
        return False


def forget_vm(vm_name: str, users: list[str]) -> int:
    """Efface les mots de passe propres à une VM supprimée (comptes donnés + chiffrement). Renvoie le nombre effacé."""
    n = sum(_delete(CRED_SERVICE, _cred_key(vm_name, u)) for u in {u.casefold() for u in users if u})
    return n + _delete(VMPW_SERVICE, vm_name.casefold())


def delete_secret(name: str) -> bool:
    return _delete(SECRET_SERVICE, name)


def set_secret(name: str, value: str) -> None:
    if not SECRET_NAME.match(name):
        raise ValueError("Nom de secret : lettres, chiffres, _ . - uniquement")
    keyring.set_password(SECRET_SERVICE, name, value)


def substitute(script: str) -> tuple[str, list[str]]:
    """Remplace {{secret:NOM}} par la valeur stockée. Renvoie (script, valeurs à masquer)."""
    values: list[str] = []

    def repl(m: re.Match) -> str:
        val = keyring.get_password(SECRET_SERVICE, m.group(1))
        if val is None:
            raise ValueError(
                f"Secret « {m.group(1)} » absent. L'utilisateur doit lancer : vmws-mcp set-secret {m.group(1)}"
            )
        values.append(val)
        return val

    return PLACEHOLDER.sub(repl, script), values


def redact(text: str, values: list[str]) -> str:
    for v in sorted({v for v in values if v}, key=len, reverse=True):
        text = text.replace(v, "***")
    return text
