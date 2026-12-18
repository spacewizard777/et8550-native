#!/usr/bin/env python3
"""Black-box sweep: run Epson's escpr2 core filter (oracle) for every PPD media type x page size x
input slot at 720 dpi with a blank page, and record the job/page header commands it emits.
Output: headers.json  {"MEDIA|SIZE|SLOT": {"rc":..,"cmds":[[name,hex],...]}}"""
import json, re, struct, subprocess, sys, itertools
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

FILT = "/usr/lib/cups/filter/epson-escpr2"
PPD = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/opt/epson-inkjet-printer-escpr2/ppds/Epson/Epson-ET-8550_Series-epson-escpr2-en.ppd")
txt = PPD.read_text(errors="replace")
SIZES = re.findall(r"^\*PageSize ([^/]+)/", txt, re.M)
MEDIA = re.findall(r"^\*MediaType ([^/]+)/", txt, re.M)
SLOTS = re.findall(r"^\*InputSlot ([^/]+)/", txt, re.M)

def walk(d):
    i, out = 0, []
    while i + 10 <= len(d):
        if d[i] == 0x1b and d[i + 1] in b"qmujpd" and d[i + 6:i + 10].isalpha():
            ln = struct.unpack("<I", d[i + 2:i + 6])[0]
            out.append([chr(d[i + 1]) + ":" + d[i + 6:i + 10].decode(), d[i + 10:i + 10 + ln].hex()])
            i += 10 + ln
        else:
            i += 1
    return out

def one(key):
    media, size, slot = key
    W = H = 64  # filter scales input to the printable area; blank page -> headers only
    args = [FILT, "EPSON ET-8550 Series", str(W), str(H), "720", "COLOR", size, media, "NONE",
            slot, "0", "0", "0", "OFF", "0", "3", "16", "0"]
    r = subprocess.run(args, input=bytes([1, 0]) + b"\xff" * (W * H * 3), capture_output=True, timeout=60)
    return "|".join(key), {"rc": r.returncode, "cmds": walk(r.stdout),
                           "err": r.stderr.decode(errors="replace")[-200:] if r.returncode else ""}

if __name__ == "__main__":
    keys = list(itertools.product(MEDIA, SIZES, SLOTS))
    with ThreadPoolExecutor(12) as ex:
        res = dict(ex.map(one, keys))
    out = Path(__file__).with_name("headers.json")
    out.write_text(json.dumps({"sizes": SIZES, "media": MEDIA, "slots": SLOTS, "runs": res}, indent=0))
    ok = sum(v["rc"] == 0 for v in res.values())
    print(f"{len(keys)} combinations, {ok} accepted by the filter -> {out}")
