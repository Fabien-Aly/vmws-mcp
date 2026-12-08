"""Ligne de commande : `vmws-mcp` (serveur MCP) et commandes réservées à l'utilisateur.

    vmws-mcp                                  lance le serveur MCP (stdio)
    vmws-mcp list                             liste les VM connues
    vmws-mcp set-credential "MaVM" Administrateur   enregistre le mot de passe invité (saisie masquée)
    vmws-mcp set-credential "*" Administrateur    … valable pour toutes les VM (clones compris)
    vmws-mcp set-vm-password "MaVM"                 mot de passe de chiffrement d'une VM chiffrée
    vmws-mcp set-secret DSRM_PASSWORD             enregistre un secret utilisable via {{secret:DSRM_PASSWORD}}
    vmws-mcp delete-secret DSRM_PASSWORD          efface un secret (lab démonté)

Les saisies passent par getpass : rien n'apparaît à l'écran ni dans l'historique.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from . import vault


def _ask(prompt: str) -> str:
    first = getpass.getpass(prompt)
    if not first or first != getpass.getpass("Confirmation : "):
        sys.exit("Saisie vide ou différente : rien n'a été enregistré.")
    return first


def main() -> None:
    parser = argparse.ArgumentParser(prog="vmws-mcp")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="lance le serveur MCP (par défaut)")
    sub.add_parser("list", help="liste les VM connues")
    c = sub.add_parser("set-credential", help="mot de passe du compte invité d'une VM")
    c.add_argument("vm", help='nom affiché de la VM, ou "*" pour toutes')
    c.add_argument("user")
    v = sub.add_parser("set-vm-password", help="mot de passe de chiffrement d'une VM chiffrée")
    v.add_argument("vm")
    s = sub.add_parser("set-secret", help="secret utilisable dans les scripts via {{secret:NOM}}")
    s.add_argument("name")
    d = sub.add_parser("delete-secret", help="efface un secret (lab démonté)")
    d.add_argument("name")
    args = parser.parse_args()

    if args.cmd in (None, "serve"):
        from .server import serve
        serve()
    elif args.cmd == "list":
        import asyncio
        from .server import vm_list
        print(asyncio.run(vm_list()))
    elif args.cmd == "set-credential":
        vault.set_guest_password(args.vm, args.user, _ask(f"Mot de passe de {args.user} sur {args.vm} : "))
        print("Enregistré dans le Gestionnaire d'identification Windows.")
    elif args.cmd == "set-vm-password":
        vault.set_vm_password(args.vm, _ask(f"Mot de passe de chiffrement de {args.vm} : "))
        print("Enregistré dans le Gestionnaire d'identification Windows.")
    elif args.cmd == "set-secret":
        vault.set_secret(args.name, _ask(f"Valeur de {args.name} : "))
        print("Enregistré dans le Gestionnaire d'identification Windows.")
    elif args.cmd == "delete-secret":
        print("Effacé." if vault.delete_secret(args.name) else f"Aucun secret « {args.name} ».")


if __name__ == "__main__":
    main()
