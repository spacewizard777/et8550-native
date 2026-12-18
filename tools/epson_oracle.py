"""Black-box oracle: run Epson's filter on a page, return per-band RGB streams."""
import struct, subprocess
W, H = 2712, 4152
F = "/usr/lib/cups/filter/epson-escpr2"
ARGS = [F, "EPSON ET-8550 Series", str(W), str(H), "720", "COLOR", "4X6FULL", "PMPHOTO_HIGH",
        "NONE", "Cassette1", "0", "0", "0", "OFF", "0", "3", "16", "0"]

def run(rgb: bytes) -> bytes:
    assert len(rgb) == W * H * 3
    return subprocess.run(ARGS, input=b"\x01\x00" + rgb, capture_output=True, check=True).stdout

def bands(job: bytes):
    out, i = [], 0
    while True:
        i = job.find(b"bsnd", i)
        if i < 0: return out
        ln = struct.unpack("<I", job[i - 4:i])[0]; p = job[i + 4:i + 4 + ln]; i += 4 + ln
        y = struct.unpack(">I", p[3:7])[0]
        L = struct.unpack(">4I", p[18:34]); o = 34; s = []
        for l in L:
            s.append(p[o:o + l]); o += (l + 7) // 8 * 8
        out.append((y, s))

def band0(rows16: bytes):
    """rows16: up to 16 lines of RGB (W*3 each); rest of page white. returns [R,G,B,T]."""
    page = rows16 + b"\xff" * (W * H * 3 - len(rows16))
    b = dict(bands(run(page)))
    return b.get(0)  # None => band skipped (all white)

def bits(b: bytes, lsb=True):
    return "".join((format(x, "08b")[::-1] if lsb else format(x, "08b")) for x in b)
