# ET-8550 ESC/P-R band formats (decoded 2026-12-17)

Clean-room notes from Windows-driver wire captures (not redistributed) and the GPL parts of epson-escpr2 1.2.44.
The tool that uses them is `et8550_prn.py`.

## Command framing

`ESC <class> <u32 LE payload_len> <4cc name> <payload>`. Band commands use class `d`.

> **Correction to the handoff:** `band_probe.py` reads the length from `idx+1`, one byte too early.
> So the `00` before `62 73 6e 64` is the high byte of the u32 length, and `bsnd` is the
> command name, not payload. The payload starts at `10 0a 98 ...`. Use `escprdump.py --bands`.

## Job preamble: the codec must be announced

| cmd | RLE (`dsnd`) | RHV2 (`bsnd`) |
|---|---|---|
| `q:setq` (9 B) | `0b 02 00 00 00 00 00 00 00` | `0b 02 00 00 00 00 03 00 00` |
| `q:seti` (10 B) | `00` + 9×`00` | `01` + 9×`00` |

`q:setq[0]` = media (0x0b = Premium Glossy). `q:setq[6]=03` and `q:seti[0]=01` switch the printer to RHV2.
Windows and escpr2 both set these together with the band codec. Don't mix them.

`j:setj` for 4×6 at 720 dpi: `00000b40 000010e0 0054 0054 00000a98 00001038 0100`, BE, giving
paper 2880×4320, margins top/left 84, raster 2712×4152. Same bytes from Windows and from escpr2 at 720.

Colour management is `p:setq` (12 B) right after `p:sttp`: `00 03 MM 00 dc 00×7`.
MM: 04 = No Color Adjustment, 05 = Color Controls/Vivid, 06 = host-adjusted. If omitted, the printer uses its default.

## `dsnd`: one raster line, RLE (escpr2 compression mode 1)

```
u16 BE x (0) | u16 BE y (line) | u8 comp = 01 | u16 BE datalen | data
```
`data` is **pixel-wise PackBits** over 3-byte R,G,B pixels:
- `0x00..0x7F` means `ctrl+1` literal pixels follow (max 128)
- `0x80..0xFF` means one pixel follows, repeated `257-ctrl` times (2..129)
- Any run of at least 2 identical pixels becomes a repeat.
- **Quirk:** if a line ends in a literal, its last pixel is split off as a separate `00 RGB` literal.

Every line is sent, white lines included. `et8550_prn.py --codec rle` reproduces Epson's encoder
**byte for byte**. Tested against `epson-escpr2 ... 720 ... 1 16 0` on an adversarial raster
(run lengths 1, 2, 3, 127–131, 257, 258), a film scan, and a solid raster: all identical.

## `bsnd`: 16-line band, RHV2 (mode 2/3, what Windows sends)

```
off size
 0   1   band height (0x10 = 16)
 1   2   BE width (0x0a98 = 2712)
 3   4   BE y of first line
 7   1   01  (constant in all captures)
 8  10   zeros
18  16   4 x u32 BE stream lengths: R, G, B, T   (T is always 2)
34  ..   R stream, zero-padded to 8 B | G | B | T stream ("d7 1f", padded to 8 B)
```
`payload_len == 34 + sum(ceil8(len_i))`, checked on **3,958 bands in all 17 captures plus fresh
escpr2 output: 0 mismatches.** All-white bands are skipped (Windows and escpr2;
an all-white page yields no bands), and band y need not be a multiple of 16 (Windows starts at the
first inked line). The last band on a 4152-line page is 8 lines high. T is the 4th "X" plane,
always zero, so its stream is always `d7 1f`.

## RHV2 plane bitstream (decoded 2026-12-18)

**Method.** Clean-room and black-box only. COPYING.EPSON section 3 forbids disassembling the library,
so `RHV2Comp.o` was never opened. Epson's filter served as an oracle: chosen pixels went in and the
output bytes were read (`rhv2-tools/epson_oracle.py`).

- **Scope.** Each colour plane is coded independently. The 16 band lines are concatenated in raster
  order into one 1-D stream. There is no vertical prediction: two identical lines cost twice one line.
- **Bit order.** Bits are packed LSB-first, so bit k sits in byte k>>3 at bit position k&7. The final
  byte is zero-padded.

### Primitives
- **cat(x)**, a signed delta from -128 to 127, coded as a JPEG-style category prefix followed by k
  magnitude bits (LSB-first). Negatives are ones' complement, as in JPEG.

  | k (bits) | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | -128 | ESC |
  |---|---|---|---|---|---|---|---|---|---|---|
  | prefix | `101` | `00` | `01` | `100` | `110` | `1110` | `11110` | `111110` | `1111110` | `1111111` |

- **run(L)**, a repeat count L ≥ 1, coded as `cat(x)` where `L-1 = zigzag(x)` (0→0, -1→1, +1→2, …).
  - L = 255 means "255, and another run code follows".
  - `1111110` in the first run position means "to the end of the band". After a 255 segment it means
    zero.

### Actions
Each action starts with a unary selector: n ones followed by a 0. The meaning of n depends on the
previous action:

| context \ n | 0 | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|---|
| start | | | SWAP | NEW | LIT | |
| after LIT | LIT | NEW | | | SWAP | |
| after NEW/REP | REP | NEW | | | SWAP | LIT |
| after SWAP | | SWAP | | NEW | LIT | |

- **NEW**: `cat(v-cur)` then `run(count-1)`. A new colour with an explicit run length (count ≥ 2).
- **SWAP**: `run(count)`. Switch back to the previous colour, which is held in a single register
  (`prev`).
- **LIT**: a series of `cat(Δ)` deltas from the left pixel. Pairs inside the block are coded as Δ=0.
  - When a run of 3 or more starts, the encoder sends its first pixel as a literal, then `ESC`, then
    `run(repeats)`.
  - A block may also simply stop at the band's last pixel.
- **REP**: `cat(v-cur)` with an implicit run length R (no run code). My encoder never emits it;
  the decoder handles it.
  - **R rule (closed 2026-12-18):** after every run, take the value that action *codes*:
    SWAP → count, NEW/REP → count−1, LIT closing ESC run → repeats. If it equals the previous coded
    value, R = value + 1. R starts at 2. A LIT block that ends at the band end without ESC does not
    update it. Verified on all 7,926 REP events in a full film-scan page (100%).
- **Band end:** a NEW on the band's very last pixel carries no run code.
- **Initial state:** `cur = 0` (a predictor only, not a real colour) and `prev = 255`.

### Epson encoder heuristics (not format rules)
These are choices Epson's encoder makes. `rhv2.py` copies them, which is safe either way:
- It never uses SWAP when `(v-cur) mod 256` is in 1..7.
- It never uses SWAP when `cur ≥ 128` and `v+cur` is in 249..256.
- A count-1 colour change goes into a LIT block.

### Verification
- **Decoder on Epson's own streams:** 300/300 random synthetic sequences decode exactly, and 264/264
  photo planes from Epson's encoding of a film scan decode exactly with no source hints.
- **Windows photo job** (a film-scan photo, printed from Windows) decodes 260/260 bands. Versus the
  raster we handed Windows: no shift, no colour bias, but fine-detail energy is 70% of the source
  (mean |Δ| 1.7). Likely cause: the capture harness drew the image with GDI+ HighQualityBicubic.
- **Windows driver capture:** `gui-nca-high.prn` (the Windows test-pattern job) decodes to the correct
  image, 196/196 bands.
- **Encoder:** 289/300 synthetic cases are byte-identical to Epson. The remainder differ only where
  Epson used REP or its private heuristics.
- **Full page:** encoding a 2712×4152 film scan gives 260 bands in 6 s, all decoding back to the source
  exactly. The size is within 0.13% of Epson's encoder. All non-band framing is byte-identical to
  Epson's RHV2 job.

## Core filter stdin protocol (needed to drive the closed encoder)

`[u8 total_pages][u8 page flag: 0 = last page][rows: width*3 bytes each]`.
Sending a single leading byte shifts every pixel by one byte.

## Stale tool

`et8550-720dpi.py` splices raw RGB into a compressed `bsnd` payload. It cannot print correctly. Use `et8550_prn.py`.
