"""Capture l'écran d'une VM par VNC (RFB 3.8 sans auth, encodage Raw) et l'enregistre en PNG."""

import socket
import struct
import sys
import zlib


def recvn(s, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = s.recv(min(n - len(buf), 1 << 20))
        if not chunk:
            raise EOFError
        buf += chunk
    return bytes(buf)


port, out = int(sys.argv[1]), sys.argv[2]
s = socket.create_connection(("127.0.0.1", port), timeout=20)
recvn(s, 12); s.sendall(b"RFB 003.008\n")
recvn(s, recvn(s, 1)[0]); s.sendall(b"\x01")
assert struct.unpack(">I", recvn(s, 4))[0] == 0
s.sendall(b"\x01")
w, h = struct.unpack(">HH", recvn(s, 4)); recvn(s, 16)
recvn(s, struct.unpack(">I", recvn(s, 4))[0])
# 32 bpp, little endian, true colour : rouge<<16, vert<<8, bleu
s.sendall(struct.pack(">BxxxBBBBHHHBBBxxx", 0, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0))
s.sendall(struct.pack(">BxH", 2, 1) + struct.pack(">i", 0))  # SetEncodings : Raw
s.sendall(struct.pack(">BBHHHH", 3, 0, 0, 0, w, h))
fb = bytearray(w * h * 4)
while True:
    t = recvn(s, 1)[0]
    if t != 0:  # autre message serveur (bell, colormap…) : on l'ignore grossièrement
        continue
    recvn(s, 1); n = struct.unpack(">H", recvn(s, 2))[0]
    for _ in range(n):
        x, y, rw, rh, enc = struct.unpack(">HHHHi", recvn(s, 12))
        data = recvn(s, rw * rh * 4)
        for row in range(rh):
            o = ((y + row) * w + x) * 4
            fb[o:o + rw * 4] = data[row * rw * 4:(row + 1) * rw * 4]
    break
s.close()
raw = b"".join(b"\x00" + bytes(fb[r * w * 4 + i * 4 + c] for i in range(w) for c in (2, 1, 0))
               for r in range(h))


def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


open(out, "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                      + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
print(f"{w}x{h} -> {out}")
