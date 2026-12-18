#!/usr/bin/env python3
"""escprdump.py - list ESC/P-R commands in a captured Epson job (clean-room, wire bytes only).
Command shape on the wire: ESC <class> <u32 LE payload length> <4-char name> <payload>.
Usage: escprdump.py job.prn [--bands]"""
import sys, struct, collections

def walk(d):
    i, n = 0, len(d)
    while i < n:
        if d[i] != 0x1b:
            i += 1; continue
        cls = d[i+1]
        if cls == ord('(') or cls in (ord('@'), 0x01, 0x00):
            # ESC/P2-style setup / REMOTE1 wrapper: ESC ( X len16 payload
            if cls == ord('('):
                ln = struct.unpack('<H', d[i+3:i+5])[0]
                yield i, f"ESC({chr(d[i+2])}", d[i+5:i+5+ln]; i += 5 + ln; continue
            i += 2; continue
        if i + 10 > n:
            break
        ln = struct.unpack('<I', d[i+2:i+6])[0]
        name = d[i+6:i+10]
        if not all(32 <= c < 127 for c in name) or ln > 50_000_000:
            i += 1; continue
        yield i, f"{chr(cls)}:{name.decode()}", d[i+10:i+10+ln]
        i += 10 + ln

def main():
    path = sys.argv[1]; bands = '--bands' in sys.argv
    d = open(path, 'rb').read()
    stats = collections.Counter(); sizes = collections.Counter()
    for off, name, p in walk(d):
        if name.endswith('bsnd'):
            stats[name] += 1; sizes[name] += len(p)
            if bands: print(f"@{off:08x} {name} len={len(p)} head={p[:24].hex(' ')}")
            continue
        print(f"@{off:08x} {name} len={len(p)} {p[:96].hex(' ')}")
    for k in stats: print(f"-- {k}: {stats[k]} bands, {sizes[k]} bytes")

if __name__ == '__main__':
    main()
