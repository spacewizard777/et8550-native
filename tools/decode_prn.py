#!/usr/bin/env python3
"""Decode an ESC/P-R .prn (RHV2 `bsnd` bands) to PNG with the clean-room decoder.
Exact for jobs from et8550_prn.py; Epson-encoded jobs may mis-decode where they use REP."""
import sys, struct
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import rhv2

def main(path, out):
    from PIL import Image
    job = Path(path).read_bytes()
    j = job.find(b"setj"); rw, rh = struct.unpack(">II", job[j + 16:j + 24])
    img = bytearray(b"\xff" * (rw * rh * 3)); i = 0; nb = err = 0
    while (i := job.find(b"bsnd", i)) >= 0:
        ln = struct.unpack("<I", job[i - 4:i])[0]; p = job[i + 4:i + 4 + ln]; i += 4 + ln
        try:
            y, w, h, rgb = rhv2.decode_band(p)
            img[y * rw * 3:(y + h) * rw * 3] = rgb; nb += 1
        except Exception as e:
            err += 1
    Image.frombytes("RGB", (rw, rh), bytes(img)).save(out)
    print(f"{nb} bands decoded, {err} failed -> {out}")

if __name__ == "__main__":
    main(*sys.argv[1:3])
