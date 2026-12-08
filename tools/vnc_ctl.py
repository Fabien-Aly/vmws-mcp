"""Pilote une VM par VNC : suite d'actions en arguments.

  Invité en clavier AZERTY (fr). key:Return | key:space | key:ctrl+alt+Delete | type:texte | pw:<vm>|<user> | wait:2 | shot:chemin.png
`pw:` lit le mot de passe dans le coffre et le tape sans jamais l'afficher.
"""

import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

import keyring

KEYS = {"Return": 0xFF0D, "Enter": 0xFF0D, "space": 0x20, "Tab": 0xFF09, "Escape": 0xFF1B, "Delete": 0xFFFF,
        "BackSpace": 0xFF08, "ctrl": 0xFFE3, "alt": 0xFFE9, "shift": 0xFFE1, "win": 0xFFEB,
        "Up": 0xFF52, "Down": 0xFF54, "Left": 0xFF51, "Right": 0xFF53,
        **{f"F{i}": 0xFFBE + i - 1 for i in range(1, 13)}}  # F1..F12 (consoles de l'installateur Debian)
SHOT = Path(__file__).with_name("vnc_shot.py")


def connect(port):
    s = socket.create_connection(("127.0.0.1", port), timeout=20)
    s.recv(12); s.sendall(b"RFB 003.008\n")
    n = s.recv(1)[0]; s.recv(n); s.sendall(b"\x01")
    assert struct.unpack(">I", s.recv(4))[0] == 0
    s.sendall(b"\x01")
    hdr = s.recv(24)
    s.recv(struct.unpack(">I", hdr[20:24])[0])
    return s


def key(s, sym, down):
    s.sendall(struct.pack(">BBHI", 4, 1 if down else 0, 0, sym))


def press(s, combo):
    syms = [KEYS.get(k, ord(k) if len(k) == 1 else None) for k in combo.split("+")]
    for sym in syms:
        key(s, sym, True); time.sleep(0.03)
    for sym in reversed(syms):
        key(s, sym, False); time.sleep(0.03)


SHIFTED = "/.+>?%"  # invité AZERTY (keyMap fr) : chiffres et ces signes demandent Maj


def type_text(s, text):
    """Invité en clavier AZERTY (fr). Un invité resté en QWERTY tape n'importe quoi (a -> q) :
    corriger d'abord son clavier (Debian : XKBLAYOUT="fr" dans /etc/default/keyboard)."""
    for ch in text:
        shift = ch.isupper() or ch.isdigit() or ch in SHIFTED
        if shift:
            key(s, KEYS["shift"], True)
        key(s, ord(ch), True); time.sleep(0.02); key(s, ord(ch), False)
        if shift:
            key(s, KEYS["shift"], False)
        time.sleep(0.04)


port = int(sys.argv[1])
s = connect(port)
for action in sys.argv[2:]:
    kind, _, arg = action.partition(":")
    if kind == "key":
        press(s, arg)
    elif kind == "type":
        type_text(s, arg)
    elif kind in ("raw", "rawshift", "rawaltgr"):  # étalonnage : keysyms envoyés tels quels
        mod = {"raw": None, "rawshift": KEYS["shift"], "rawaltgr": 0xFFEA}[kind]
        for ch in arg:
            if mod: key(s, mod, True)
            key(s, ord(ch), True); time.sleep(0.02); key(s, ord(ch), False)
            if mod: key(s, mod, False)
            time.sleep(0.03)
    elif kind == "pw":
        vm, user = arg.split("|")
        pw = keyring.get_password("vmws-mcp", f"{vm.casefold()}|{user.casefold()}")
        if pw is None:
            raise SystemExit("mot de passe absent du coffre")
        type_text(s, pw)
        print("mot de passe tapé (non affiché)")
    elif kind == "click":
        x, y = map(int, arg.split(","))
        for mask in (0, 1, 0):
            s.sendall(struct.pack(">BBHH", 5, mask, x, y)); time.sleep(0.08)
    elif kind in ("mdown", "mup"):
        x, y = map(int, arg.split(","))
        s.sendall(struct.pack(">BBHH", 5, 0, x, y)); time.sleep(0.05)
        s.sendall(struct.pack(">BBHH", 5, 1 if kind == "mdown" else 0, x, y))
    elif kind == "wait":
        time.sleep(float(arg))
    elif kind == "shot":
        subprocess.run([sys.executable, str(SHOT), str(port), arg], check=True, capture_output=True)
        print("capture :", arg)
s.close()
