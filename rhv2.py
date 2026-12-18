#!/usr/bin/env python3
"""rhv2.py - clean-room encoder/decoder for Epson's RHV2 band compression (ESC/P-R `bsnd`).

Derived black-box only: Epson's Linux filter was run as an oracle (pixels in, bytes out).
The proprietary library was never disassembled or decompiled. See BAND-FORMAT.md.

Plane bitstream (one colour plane of one band, raster order over all band lines):
  bits are packed LSB-first; the stream is a sequence of actions, each prefixed by a
  unary selector (n ones + 0) whose meaning depends on the previous action (context).

  context  n=0   n=1   n=2   n=3   n=4   n=5
  start    -     -     SWAP  NEW   LIT
  LIT      LIT   NEW   -     -     SWAP
  NEW      REP   NEW   -     -     SWAP  LIT
  SWAP     -     SWAP  -     NEW   LIT

  NEW  : cat(v - cur) + run(count-1)      new colour, explicit run
  SWAP : run(count)                       back to the previous colour
  REP  : cat(v - cur)                     new colour, implicit run length (encoder never emits)
  LIT  : cat(delta)... until ESC, then run(repeats of the last literal); a block may also
         simply end at the band's last pixel.
  cat  : JPEG-style category Huffman + LSB-first magnitude, negatives ones-complemented.
  run  : cat(zigzag^-1(L-1)); L=255 means "255 and another run code follows";
         '1111110' = to end of band (first code) / zero (after a 255 segment).
State: cur=0 (predictor only), prev=255 at band start.
"""

_PRE = {0: "101", 1: "00", 2: "01", 3: "100", 4: "110", 5: "1110", 6: "11110", 7: "111110"}
ESC, END = "1111111", "1111110"
SEL = {"start": {"SWAP": 2, "NEW": 3, "LIT": 4},
       "LIT":   {"LIT": 0, "NEW": 1, "SWAP": 4},
       "NEW":   {"REP": 0, "NEW": 1, "SWAP": 4, "LIT": 5},
       "SWAP":  {"SWAP": 1, "NEW": 3, "LIT": 4}}
SELBITS = {c: {a: "1" * n + "0" for a, n in t.items()} for c, t in SEL.items()}

CAT = [None] * 256          # indexed by delta & 255
for _x in range(-128, 128):
    if _x == 0: _c = "101"
    elif _x == -128: _c = "1111110"
    else:
        _k = abs(_x).bit_length(); _v = _x if _x > 0 else _x + (1 << _k) - 1
        _c = _PRE[_k] + "".join("1" if (_v >> i) & 1 else "0" for i in range(_k))
    CAT[_x & 255] = _c

def _runcode(L):
    z = L - 1
    return CAT[((z >> 1) if not z & 1 else -((z + 1) >> 1)) & 255]

RUNCODE = [None] + [_runcode(L) for L in range(1, 256)]

def run_bits(L, to_end):
    if to_end:
        return END
    if L < 255:
        return RUNCODE[L] if L else END
    out = []
    while L >= 255:
        out.append(RUNCODE[255]); L -= 255
    out.append(RUNCODE[L] if L else END)
    return "".join(out)

import re as _re
_RUN_RE = _re.compile(rb"(.)\1*", _re.S)

def _runs(data):
    """[(value, count)] runs of equal bytes."""
    return [(m.group()[0], m.end() - m.start()) for m in _RUN_RE.finditer(data)]

def _swap_ok(v, cur):
    d = (v - cur) & 255
    if 1 <= d <= 7:                      # Epson's encoder never swaps here
        return False
    if cur >= 128 and 249 <= v + cur <= 256:   # second avoidance band observed in Epson output
        return False
    return True

def encode_bits(plane):
    runs = _runs(plane); nr = len(runs)
    cur, prev, real, ctx = 0, 255, False, "start"
    out = []; ap = out.append
    r = 0
    while r < nr:
        v, c = runs[r]; last = r == nr - 1
        if v == prev and v != cur and _swap_ok(v, cur):
            ap(SELBITS[ctx]["SWAP"]); ap(run_bits(c, last))
            prev, cur, ctx = cur, v, "SWAP"; r += 1
        elif c >= 2:
            ap(SELBITS[ctx]["NEW"]); ap(CAT[(v - cur) & 255]); ap(run_bits(c - 1, last))
            if real and v != cur: prev = cur
            cur, real, ctx = v, True, "NEW"; r += 1
        else:
            ap(SELBITS[ctx]["LIT"])
            while True:
                v, c = runs[r]; last = r == nr - 1
                ap(CAT[(v - cur) & 255])
                if real and v != cur: prev = cur
                cur, real = v, True
                if c >= 3:
                    ap(ESC); ap(run_bits(c - 1, last)); r += 1; break
                if c == 2:
                    ap("101")                       # second pixel of a pair: delta 0
                r += 1
                if last:
                    break                           # block ends at band end without ESC
            ctx = "LIT"
    return "".join(out)

def pack(bits):
    if not bits:
        return b""
    nb = (len(bits) + 7) // 8
    return int(bits[::-1], 2).to_bytes(nb, "little")

def encode_plane(plane):
    return pack(encode_bits(plane))

# ----------------------------------------------------------------------------- decoder
INV = {c: {n: a for a, n in t.items()} for c, t in SEL.items()}

class _Bits:
    __slots__ = ("v", "p", "n")
    def __init__(self, data):
        self.v = int.from_bytes(data, "little"); self.p = 0; self.n = len(data) * 8
    def bit(self):
        if self.p >= self.n: raise EOFError("stream exhausted")
        b = (self.v >> self.p) & 1; self.p += 1; return b
    def bits(self, k):
        x = (self.v >> self.p) & ((1 << k) - 1); self.p += k; return x

def _read_cat(b):
    if b.bit() == 0:
        k = 1 if b.bit() == 0 else 2
    elif b.bit() == 0:
        if b.bit() == 1: return 0
        k = 3
    else:
        ones = 2
        while ones < 7 and b.bit() == 1: ones += 1
        if ones == 7: return "ESC"
        if ones == 6: return -128
        k = ones + 2
    v = b.bits(k)
    return v if v >> (k - 1) else v - (1 << k) + 1

def _read_run(b):
    total, first = 0, True
    while True:
        x = _read_cat(b)
        if x == -128 and True:
            # '1111110' : to-end (first code) or zero continuation
            return None if first else total
        if x == "ESC": raise ValueError("ESC in run position")
        L = (2 * x if x >= 0 else -2 * x - 1) + 1
        total += L; first = False
        if L != 255: return total

def decode_plane(data, npx):
    """Decode one plane (Epson's or ours). REP length R: each run's *coded* value L
    (SWAP: count, NEW/REP: count-1, LIT closing ESC run: repeats) is compared with the previous
    coded value; when equal, R = L + 1. R starts at 2. Verified on 7,926 photo REP events."""
    b = _Bits(data); out = bytearray()
    cur, prev, real, ctx = 0, 255, False, "start"
    R, lastc = 2, None
    while len(out) < npx:
        n = 0
        while b.bit(): n += 1
        act = INV[ctx].get(n)
        if act is None: raise ValueError(f"selector n={n} undefined in context {ctx}")
        if act == "SWAP":
            L = _read_run(b); c = npx - len(out) if L is None else L
            v = prev; prev, cur, real = cur, v, True
            out += bytes([v]) * c; ctx = "SWAP"
            if c == lastc: R = c + 1          # R tracks the *coded* run value (SWAP codes count)
            lastc = c
        elif act in ("NEW", "REP"):
            v = (cur + _read_cat(b)) & 255
            if act == "REP": c = R
            elif len(out) + 1 == npx: c = 1       # NEW on the band's last pixel: no run code
            else:
                L = _read_run(b); c = npx - len(out) if L is None else L + 1
            if real and v != cur: prev = cur
            cur, real = v, True; out += bytes([v]) * c; ctx = "NEW"
            if c - 1 == lastc: R = c          # NEW/REP code count-1
            lastc = c - 1
        else:
            while True:
                d = _read_cat(b)
                if d == "ESC":
                    L = _read_run(b); c = npx - len(out) if L is None else L
                    out += bytes([cur]) * c
                    if c == lastc: R = c + 1      # ESC run codes its repeat count
                    lastc = c
                    break
                v = (cur + d) & 255
                if real and v != cur: prev = cur
                cur, real = v, True; out.append(v)
                if len(out) >= npx: break
            ctx = "LIT"
    return bytes(out[:npx])

# ----------------------------------------------------------------------------- bsnd band
def encode_band(rgb, width, height, y):
    """rgb: height*width*3 bytes (R,G,B interleaved). Returns the bsnd payload."""
    import struct
    planes = [encode_plane(rgb[k::3]) for k in range(3)] + [bytes.fromhex("d71f")]  # X plane = 0
    hdr = bytes([height]) + struct.pack(">HI", width, y) + b"\x01" + bytes(10)
    hdr += struct.pack(">4I", *[len(p) for p in planes])
    return hdr + b"".join(p + bytes(-len(p) % 8) for p in planes)

def decode_band(payload):
    import struct
    h, w = payload[0], struct.unpack(">H", payload[1:3])[0]
    y = struct.unpack(">I", payload[3:7])[0]
    L = struct.unpack(">4I", payload[18:34]); o = 34; planes = []
    for l in L:
        planes.append(payload[o:o + l]); o += (l + 7) // 8 * 8
    ch = [decode_plane(planes[k], w * h) for k in range(3)]
    rgb = bytearray(w * h * 3)
    for k in range(3): rgb[k::3] = ch[k]
    return y, w, h, bytes(rgb)
