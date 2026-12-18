#!/usr/bin/env python3
"""et8550_prn.py - native 720-dpi ESC/P-R job builder for the Epson ET-8550.

Takes an RGB image (already colour-managed, e.g. darktable output with the
paper ICC applied) and writes a .prn for `lp -o raw`. Printer-side colour
management is set to "No Color Adjustment" (NCA), the same p:setq the Windows
driver sends, so the ICC you applied is the only colour transform.

Codecs
  rle   (default) Pure Python. Emits ESC/P-R `dsnd` lines with pixel PackBits.
        Byte-identical to Epson's own epson-escpr2 encoder in RLE mode
        (verified, see BAND-FORMAT.md). No dependencies beyond Pillow.
  rhv2  Pure Python RHV2 `bsnd` bands (clean-room codec in rhv2.py, ~6 s/page).
        Same band format the Windows driver sends; ~30% smaller than RLE here.
        Every stream is verified to decode back to the source raster (--verify).
  rhv2-epson  Runs Epson's own RHV2 encoder (installed CUPS core filter
        /usr/lib/cups/filter/epson-escpr2) at 720 dpi, then inserts the NCA p:setq.

Clean-room: framing derived from captured wire bytes and the GPL filter source.

Examples
  et8550_prn.py photo.tif -o photo.prn                  # exact 2712x4152 RGB
  et8550_prn.py photo.tif -o photo.prn --fit            # resize to fill 4x6
  et8550_prn.py photo.tif -o photo.prn --codec rhv2 --print
"""
import argparse, struct, subprocess, sys
from pathlib import Path

# ---- paper geometry + media/quality ids: generated from Epson's filter (black-box sweep) ----
sys.path.insert(0, str(Path(__file__).resolve().parent))
from paper_tables import PAPERS, MEDIA   # PAPERS[size]=(pw,ph,top,left,rw,rh,label); MEDIA[m]=(id,quality,label)
ALIASES = {"4x6": "4X6FULL", "4x6-borderless": "T4X6FULL", "5x7": "2L", "5x7-borderless": "T2L",
           "8x10": "8x10", "8x10-borderless": "T8x10", "letter": "Letter", "letter-borderless": "TLetter",
           "a4": "A4", "a4-borderless": "TA4", "a3+": "A3+", "13x19": "A3+", "13x19-borderless": "TA3+",
           "pgpp": "PMPHOTO_HIGH"}
CM_MODES = {"nca": 0x04, "vivid": 0x05, "host": 0x06}  # p:setq byte2, from captures

PJL = bytes.fromhex("0000001b0140454a4c20313238342e340a40454a4c20202020200a")
REMOTE1_START = bytes.fromhex(  # ESC@ + ESC(R REMOTE1 TI/JS/JH/HD/PP/US/US + exit; from epson-escpr2 output
    "1b401b285208000052454d4f5445315449080000076c01010101014a530400000000004a480e00"
    "00000000000045534350524c6962484403000003045050030000010155530300000500555303"
    "000008001b000000")
REMOTE1_END = bytes.fromhex("1b401b285208000052454d4f5445314a450100001b000000")

# --- Windows-driver preamble (default). Jobs built with the Linux-filter preamble above printed with
# ink smears on heavy coverage; Windows jobs of the same image did not. The Windows remote-mode block
# additionally carries DP/SN/US/DR (DR 0x42: likely drying time), HD 03 02, and the job adds
# ESC(A, m:seti, m:setm (paper id) and u:chku. Replicated byte-for-byte from Windows captures.
def _ti():
    import datetime
    t = datetime.datetime.now()
    return b"TI\x08\x00\x00" + struct.pack(">HBBBBB", t.year, t.month, t.day, t.hour, t.minute, t.second)

def _remote(body):
    return b"\x1b@\x1b@\x1b(R\x08\x00\x00REMOTE1" + body + b"\x1b\x00\x00\x00"

# Paper source = last byte of remote-mode PP (from Epson's filter, black-box per InputSlot):
SOURCES = {"rear": 0x00, "cassette1": 0x01, "cassette2": 0x02, "auto": 0xFF}
SMALL_SIZES = {"4X6FULL", "T4X6FULL", "2L", "T2L", "L", "TL", "4X7", "T4X7", "Postcard", "TPostcard", "A6", "INDEX5"}
SOURCE = None   # None = by size: photo sizes -> cassette1, larger -> cassette2

def source_byte(paper):
    if SOURCE is not None:
        return SOURCES[SOURCE]
    return SOURCES["cassette1"] if paper in SMALL_SIZES else SOURCES["cassette2"]

def windows_preamble(paper="4X6FULL"):
    import os
    jh = b"JH\x0c\x00\x00\x01" + os.urandom(4) + bytes.fromhex("525400c26db1")
    r1 = _remote(_ti() + bytes.fromhex("55530300000800" "4a53040000000000") + jh + bytes.fromhex("48440300000302"))
    pad = (b"\x1b(d\xff\x7f" + bytes(32767)) * 2
    pjl = bytes.fromhex("0000001b0140454a4c20313238342e340a40454a4c20202020200a")
    r2 = _remote(_ti() + bytes.fromhex(
        "445002000000" "534e010000"
        "55530300000001" "55530300000100" "55530300000200" "55530300000700" "55530300000800" "55530300000a00"
        "44520400004200 00".replace(" ", "") + "505003000001" + f"{source_byte(paper):02x}"))
    return pjl + r1 + pad + pjl + r2 + b"\x1b(A\x09\x00" + bytes(9)

WINDOWS_END = (b"\x1b@\x1b(R\x08\x00\x00REMOTE1LD\x00\x00\x1b\x00\x00\x00"
               b"\x1b@\x1b(R\x08\x00\x00REMOTE1LD\x00\x00JE\x01\x00\x00\x1b\x00\x00\x00")


def cmd(cls: bytes, name: bytes, payload: bytes = b"") -> bytes:
    """ESC <class> <u32 LE len> <4cc> <payload>"""
    return b"\x1b" + cls + struct.pack("<I", len(payload)) + name + payload


PREAMBLE = "windows"   # or "linux" (Epson Linux-filter style)

def job_header(paper, media, codec, cm):
    from paper_ids import MSID
    pw, ph, mt, ml, rw, rh, _ = PAPERS[paper]
    mid, qual, _ = MEDIA[media]
    rhv2 = codec == "rhv2"
    win = PREAMBLE == "windows" and MSID.get(paper) is not None
    linux_pre = REMOTE1_START.replace(bytes.fromhex("50500300000101"), bytes.fromhex("505003000001") + bytes([source_byte(paper)]))
    out = (windows_preamble(paper) if win else PJL + linux_pre) + b"\x1b(R\x06\x00\x00ESCPR"
    # q:setq byte6 = 03 and q:seti byte0 = 01 announce RHV2 bands; 00/00 for RLE.
    out += cmd(b"q", b"setq", bytes([mid, qual, 0, 0, 0, 0, 0x03 if rhv2 else 0, 0, 0]))
    out += cmd(b"q", b"seti", bytes([1 if rhv2 else 0]) + bytes(9))
    if win:
        out += cmd(b"m", b"seti", b"\x00")
        out += cmd(b"m", b"setm", bytes([MSID[paper], 0, 0, 0x63, 0, 0, 0]))
        out += cmd(b"u", b"chku", b"\x01\x00")
    out += cmd(b"j", b"setj", struct.pack(">IIhhIIH", pw, ph, mt, ml, rw, rh, 0x0100))
    out += cmd(b"p", b"sttp")
    if cm is not None:
        out += cmd(b"p", b"setq", bytes([0x00, 0x03, cm, 0x00, 0xDC]) + bytes(7))
    out += cmd(b"p", b"setn", b"\x00")
    return out


def job_footer():
    end = WINDOWS_END if PREAMBLE == "windows" else REMOTE1_END
    return cmd(b"p", b"endp", b"\x00") + cmd(b"j", b"endj") + end


def packbits_pixels(row: bytes) -> bytes:
    """Pixel-wise PackBits on 3-byte RGB pixels, matching Epson's RLE.
    ctrl 0x00..0x7F: ctrl+1 literal pixels follow.
    ctrl 0x80..0xFF: one pixel follows, repeated 257-ctrl times (2..129)."""
    px = [row[i:i + 3] for i in range(0, len(row), 3)]
    n, i, lit_start, out = len(px), 0, 0, bytearray()
    while i < n:
        j = i + 1
        while j < n and j - i < 129 and px[j] == px[i]:
            j += 1
        if j - i >= 2:
            for s in range(lit_start, i, 128):  # flush pending literals
                e = min(s + 128, i)
                out.append(e - s - 1); out += row[s * 3:e * 3]
            out.append(257 - (j - i)); out += px[i]
            i = lit_start = j
        else:
            i += 1
    # Epson quirk: a trailing literal always has its final pixel split off
    # as a separate 1-pixel literal (trailing runs are left alone).
    end = n - 1 if n - lit_start >= 2 else n
    for s in range(lit_start, end, 128):
        e = min(s + 128, end)
        out.append(e - s - 1); out += row[s * 3:e * 3]
    if end != n:
        out.append(0); out += row[end * 3:n * 3]
    return bytes(out)


def rle_bands(rgb: bytes, w: int, h: int) -> bytes:
    stride, parts = w * 3, []
    for y in range(h):
        data = packbits_pixels(rgb[y * stride:(y + 1) * stride])
        # dsnd payload: x u16 BE, y u16 BE, comp u8 (1=RLE), datalen u16 BE, data
        parts.append(cmd(b"d", b"dsnd", struct.pack(">HHBH", 0, y, 1, len(data)) + data))
    return b"".join(parts)


def build_rle(rgb, paper, media, cm):
    _, _, _, _, rw, rh, _ = PAPERS[paper]
    return job_header(paper, media, "rle", cm) + rle_bands(rgb, rw, rh) + job_footer()


def build_rhv2(rgb, paper, media, cm, verify=False):
    import rhv2
    _, _, _, _, rw, rh, _ = PAPERS[paper]
    parts = []
    for y in range(0, rh, 16):
        h = min(16, rh - y)
        band = rgb[y * rw * 3:(y + h) * rw * 3]
        if band.count(255) == len(band):
            continue                     # Epson never sends all-white bands; neither do we
        p = rhv2.encode_band(band, rw, h, y)
        if verify and rhv2.decode_band(p)[3] != band:
            raise SystemExit(f"rhv2 self-check failed at band y={y}")
        parts.append(cmd(b"d", b"bsnd", p))
    return job_header(paper, media, "rhv2", cm) + b"".join(parts) + job_footer()


def build_rhv2_epson(rgb, paper, media, cm, filt="/usr/lib/cups/filter/epson-escpr2"):
    _, _, _, _, rw, rh, _ = PAPERS[paper]
    args = [filt, "EPSON ET-8550 Series", str(rw), str(rh), "720", "COLOR", paper,
            media, "NONE", "Cassette1", "0", "0", "0", "OFF", "0", "3", "16", "0"]
    # stdin protocol: [total pages][page flag: 0 = last page][rows of RGB]
    r = subprocess.run(args, input=bytes([1, 0]) + rgb, capture_output=True, check=True)
    job = r.stdout
    sttp = cmd(b"p", b"sttp")
    if cm is not None and job.count(sttp) == 1:
        job = job.replace(sttp, sttp + cmd(b"p", b"setq", bytes([0, 3, cm, 0, 0xDC]) + bytes(7)))
    return job


def load_rgb(path: Path, w: int, h: int, fit: bool) -> bytes:
    from PIL import Image, ImageOps
    im = Image.open(path)
    im = ImageOps.exif_transpose(im)
    if im.mode != "RGB":
        if im.mode not in ("RGBA", "L", "P"):
            print(f"warning: mode {im.mode} -> 8-bit RGB via Pillow; export 8-bit sRGB/RGB TIFF to be safe",
                  file=sys.stderr)
        im = im.convert("RGB")  # no ICC transform: pixel values pass through
    if (im.width > im.height) != (w > h):
        im = im.rotate(90, expand=True)
    if im.size != (w, h):
        if not fit:
            sys.exit(f"error: image is {im.width}x{im.height}, need {w}x{h} (use --fit to resize/crop)")
        im = ImageOps.fit(im, (w, h), Image.Resampling.LANCZOS)
    return im.tobytes()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image", type=Path, nargs="?", help="input image, or raw RGB with --raw")
    ap.add_argument("-o", "--out", type=Path)
    ap.add_argument("--raw", action="store_true", help="input is headerless 8-bit RGB at raster size")
    ap.add_argument("--paper", default="4X6FULL", help="Epson size name (T-prefix = borderless) or alias; --list")
    ap.add_argument("--media", default="PMPHOTO_HIGH", help="media+quality (e.g. PLATINA_HIGH, VELVET_FINE_HIGH); --list")
    ap.add_argument("--list", action="store_true", help="list papers and media, then exit")
    ap.add_argument("--codec", default="rle", choices=["rle", "rhv2", "rhv2-epson"])
    ap.add_argument("--source", choices=["auto", "cassette1", "cassette2", "rear"],
                    help="paper source (default: cassette1 for photo sizes, cassette2 for larger)")
    ap.add_argument("--verify", action="store_true", help="rhv2: decode every band and compare (slow, ~3 min)")
    ap.add_argument("--cm", default="nca", choices=[*CM_MODES, "printer"],
                    help="printer colour mode; 'printer' = omit p:setq (driver default)")
    ap.add_argument("--fit", action="store_true", help="resize+center-crop to the raster")
    ap.add_argument("--print", dest="do_print", action="store_true", help="lp -o raw to the queue")
    ap.add_argument("--queue", default="EPSON-ET-8550-escpr2")
    a = ap.parse_args()
    if a.list:
        for k, v in PAPERS.items(): print(f"paper {k:10s} {v[4]}x{v[5]} px  {v[6]}")
        for k, v in MEDIA.items(): print(f"media {k:18s} id=0x{v[0]:02x} quality={v[1]}  {v[2]}")
        print("aliases:", ", ".join(f"{k}={v}" for k, v in ALIASES.items())); return
    a.paper = ALIASES.get(a.paper, a.paper); a.media = ALIASES.get(a.media, a.media)
    if a.paper not in PAPERS or a.media not in MEDIA:
        sys.exit("unknown --paper/--media; see --list")
    if not a.image or not a.out:
        sys.exit("image and -o/--out are required")

    _, _, _, _, rw, rh, _ = PAPERS[a.paper]
    if a.raw:
        rgb = a.image.read_bytes()
        if len(rgb) != rw * rh * 3:
            sys.exit(f"error: raw size {len(rgb)} != {rw}x{rh}x3 = {rw * rh * 3}")
    else:
        rgb = load_rgb(a.image, rw, rh, a.fit)
    cm = None if a.cm == "printer" else CM_MODES[a.cm]
    global SOURCE
    SOURCE = None if a.source is None else a.source
    if a.codec == "rle":
        job = build_rle(rgb, a.paper, a.media, cm)
    elif a.codec == "rhv2":
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        job = build_rhv2(rgb, a.paper, a.media, cm, a.verify)
    else:
        job = build_rhv2_epson(rgb, a.paper, a.media, cm)
    a.out.write_bytes(job)
    print(f"{a.out}: {len(job):,} bytes, {rw}x{rh} @720dpi, codec={a.codec}, cm={a.cm}")
    if a.do_print:
        subprocess.run(["lp", "-d", a.queue, "-o", "raw", "-t", a.out.stem, str(a.out)], check=True)


if __name__ == "__main__":
    main()
