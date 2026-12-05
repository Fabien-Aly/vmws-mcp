"""Mini-client VNC (RFB 3.8, sans auth) : appuie sur Espace pendant N secondes (« Press any key to boot from CD »)."""

import socket
import struct
import sys
import time

port, seconds = int(sys.argv[1]), float(sys.argv[2])
deadline = time.time() + 60
while True:  # la VM vient de démarrer : le port VNC peut tarder
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        break
    except OSError:
        if time.time() > deadline:
            raise SystemExit("VNC injoignable")
        time.sleep(0.5)
s.recv(12)
s.sendall(b"RFB 003.008\n")
n = s.recv(1)[0]
types = s.recv(n)
if 1 not in types:
    raise SystemExit(f"auth None non proposée : {list(types)}")
s.sendall(b"\x01")
if struct.unpack(">I", s.recv(4))[0] != 0:
    raise SystemExit("échec sécurité VNC")
s.sendall(b"\x01")  # ClientInit (partagé)
hdr = s.recv(24)
s.recv(struct.unpack(">I", hdr[20:24])[0])
end, count = time.time() + seconds, 0
while time.time() < end:
    for down in (1, 0):
        s.sendall(struct.pack(">BBHI", 4, down, 0, 0x20))
    count += 1
    time.sleep(0.4)
s.close()
print(f"{count} appuis sur Espace envoyés")
