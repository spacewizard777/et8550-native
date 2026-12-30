# ET-8550 native Linux printing — capability tracker

Goal: everything a Windows/macOS user can do for photo printing, driven from Linux (darktable → ICC →
`et8550_prn.py` → printer), with printer colour management off.

Legend: ✅ done and verified · 🟡 implemented, not yet proven on paper · ⬜ open · ⏸ deferred

## Capability matrix (updated 2026-12-18)

| Area | Status | Notes / evidence |
|---|---|---|
| 720 dpi RGB raster (Windows resolution) | 🟡 | Same `j:setj` as the Windows captures. |
| Colour mgmt off (No Color Adjustment) | 🟡 | `p:setq … 04` is byte-identical to the Windows NCA capture. |
| RHV2 compression (pure Python) | 🟡 | Round-trips exactly; framing identical to Epson's encoder. See BAND-FORMAT.md. |
| RLE compression (fallback) | 🟡 | Byte-identical to Epson's RLE output. |
| Paper sizes (34 in PPD) | 🟡 | `paper_tables.py`, generated from the filter oracle. Headers match Epson for every size spot-checked. |
| Borderless (12 sizes) | 🟡 | Negative margins plus expanded raster, from the oracle. Matches Epson for T4X6, T2L, TLetter. |
| Media types (12 families, 25 media/quality) | 🟡 | `q:setq` byte 0 = media ID. Matches Epson for 5 media spot-checked. |
| Quality levels | 🟡 | `q:setq` byte 1 = 0 Standard, 1 High, 2 Best/Max. Windows "Best" on Premium Glossy sends the same byte as High (captures). |
| Paper source selection | 🟡 | `--source auto/cassette1/cassette2/rear`. It is the last byte of remote-mode `PP 03 00 00 01 xx` (00 rear, 01 cassette 1, 02 cassette 2, ff auto), found black-box from Epson's filter. Default by size. **Rear feed proven 2026-12-18**: 8×10 UInkIt transparency film, 720 dpi NCA, clean, with a monotonic 21-step wedge. |
| Letter, matte, rear feed | ✅ | **Proven 2026-12-30**: Letter, Epson Ultra Premium Presentation Matte, rear feed, EPSON Vivid, `--paper matte --quality high`. Clean sheet, judged near perfect. Windows \"Best\" on Premium Presentation Matte sends `q:setq 05 01` (quality 1), not the PPD's PMMATT_HIGH `05 02`. With `--quality high` our header matches Windows' \"Rear Paper Feeder\" byte for byte, apart from the colour-mode byte. Windows' \"Rear Paper Feed Slot\" bin sends `PP 00 02 00` and a 7270-row page (about 0.79 in bottom margin). `DR 42` is the same for every media and source, and the job has no head-height command. |
| Windows-only media (not in PPD) | ⬜ | See T6. |
| Windows job preamble (remote-mode DP/SN/US/DR/HD, `ESC(A`, `m:seti`, `m:setm`, `u:chku`, `LD` footer) | 🟡 | Default since 2026-12-18. Byte-identical to the Windows job except timestamp and job ID. Added because Linux-preamble jobs smeared on heavy ink and Windows jobs did not; `DR 42` is likely drying time. `m:setm[0]` = EPS_MSID paper ID (`paper_ids.py`). `PREAMBLE = "linux"` restores the old header. |
| Custom paper sizes | ⬜ | Epson size ID 99 is "user". See T8. |
| CD/DVD printing | ⏸ | Low priority. |
| Decode Epson's own photo jobs (REP rule) | ✅ | REP rule closed; 264/264 Epson photo planes and 260/260 Windows bands decode. |
| Windows-route softening | ⬜ | Windows job has 70% of the source's fine detail; suspect the capture harness's bicubic DrawImage. See T11. |
| Workflow integration (darktable export → print) | ⬜ | See T9. |

## Tasks

| ID | Task | Depends on | Method | Done when |
|---|---|---|---|---|
| T1 | **First real print**, 4×6 bordered, Premium Glossy, `--codec rhv2` | — | Print the test target (see Test protocol) | Printer accepts the job; no banding or offset; full image present |
| T2 | Colour parity vs Windows | T1 | Same file through Windows NCA and `et8550_prn.py`; compare under D50 (or scan both) | No visible difference; ΔE check if a spectro/scanner is available |
| T3 | Prove each geometry class on paper: borderless 4×6, 5×7, Letter/8×10, A3+ (13×19) | T1 | One print each | Correct placement, borderless bleed on all edges |
| T4 | Decide whether to emit `m:seti`/`m:setm`/`u:chku` like Windows | T1 | Windows captures for 3+ sizes and 2 sources; diff | Semantics documented; emitted when proven needed (e.g. for source selection) |
| T5 | **Paper source** (cassette, photo tray, rear feed) | T4 | Capture one Windows job per source, same size and media; diff non-band commands | Source byte(s) known; `--source` option; one print per source. *Rear feed ⏸ today.* |
| T6 | Windows-only media list (e.g. other Epson fine-art and matte papers) | — | Capture one job per Windows media choice; record `q:setq[0..1]` | Table extended; one print on each supported paper |
| T7 | ✅ Close the REP rule | — | Fitted on 7,926 photo events, 100% | Done 2026-12-18: Windows photo capture decodes cleanly |
| T11 | Separate harness vs driver softening | — | Re-capture with nearest-neighbour DrawImage; decode and compare | Know whether Epson's driver itself filters |
| T8 | Custom sizes | T5 | Oracle sweep with `Custom.WxH` page sizes | Arbitrary size works, verified on paper |
| T9 | darktable → print hook | T1 | Export script / CUPS raw queue wrapper | One-command print from darktable |
| T10 | Large-format performance (A3+ ≈ 132 MP) | T3 | Time encode; optimise if >2 min | Acceptable runtime and memory |

## Test protocol (T1/T2)
- Use **one colour test target** that includes a grey step wedge, rather than separate colour and B&W
  tests. Grey patches are the most sensitive detector of colour casts, and colour patches catch
  channel swaps or gamut problems.
- Reuse an image already printed through Windows (or Epson's Linux filter) as the comparison
  reference. Same file, same paper, same session.
- Print order:
  1. Print `--codec rhv2` first.
  2. If it fails, print `--codec rle`, which isolates the codec from the header.
  3. If that also fails, print `--codec rhv2-epson`, which isolates our header from Epson's.

## Method rules
- Clean-room only: black-box oracle runs, wire captures, the GPL filter source and the PPD. Epson's
  closed library and the Windows driver are **not** disassembled (COPYING.EPSON, section 3). REA is
  used only on permitted artifacts.
- Tooling: `capability-sweep/sweep.py` (oracle sweep → `headers.json` → `paper_tables.py`),
  `rhv2-tools/` (conformance, decoder), `escprdump.py` (command diff).
