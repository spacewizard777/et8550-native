#!/usr/bin/env python3
"""Black-box conformance: random pixel sequences through Epson's filter vs rhv2.py.
Reports byte-identity, decode(Epson) correctness and encoder round-trip."""
import sys, random
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); sys.path.insert(1, str(Path(__file__).resolve().parent))
import rhv2
from epson_oracle import band0, W

def gen(rng):
    seq = []
    for _ in range(rng.randrange(3, 9)):
        t = rng.random()
        cols = [v for i, v in enumerate(seq) if i == 0 or seq[i - 1] != v]
        if t < 0.3: seq += [rng.randrange(256)] * rng.randrange(2, 7)
        elif t < 0.5 and len(cols) > 1: seq += [cols[-2]] * rng.randrange(1, 6)
        elif t < 0.65 and cols: seq += [rng.choice(cols)] * rng.randrange(1, 6)
        else: seq += [rng.randrange(256) for _ in range(rng.randrange(1, 5))]
    return seq

if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    rng = random.Random(int(sys.argv[2]) if len(sys.argv) > 2 else 1)
    same = dec = rt = 0
    for _ in range(n):
        s = gen(rng); px = bytes(s + [255] * (W * 16 - len(s)))
        ep = band0(bytes(b for v in px for b in (v, 255, 255)))[0]
        mine = rhv2.encode_plane(px)
        same += mine == ep; rt += rhv2.decode_plane(mine, len(px)) == px
        try: dec += rhv2.decode_plane(ep, len(px)) == px
        except Exception: pass
    print(f"{n} cases: identical to Epson {same}, decode(Epson) exact {dec}, own round-trip {rt}")
