# ET-8550 native printing: operator guide

`et8550-native` prints photos at 720 dpi using only Linux: no Windows VM and no Epson closed-source
encoder. It builds the same job the Windows driver builds, checks it, and sends it to the printer
unchanged.

## Quick start

```bash
et8550-native                                   # guided menu: pick the file, paper, size and so on
et8550-native photo.jpg                         # 4x6 Premium Glossy, Best quality, colour picked automatically
et8550-native photo.jpg --size 5x7 --borderless
et8550-native scan.tif --paper velvet --size letter --mode bw
et8550-native photo.jpg --dry-run               # build and check the job, but don't print
```

Before sending, it shows a summary and asks you to confirm the paper is loaded. Add `--yes` to skip
that question in scripts.

## Options

| Option | Values | Default |
|---|---|---|
| `--paper` | `pgpp` Premium Glossy · `ultra` Ultra Glossy · `semigloss` · `luster` · `matte` · `velvet` Velvet Fine Art · `hotpress` / `hotpressnat` Hot Press Bright / Natural (cotton rag; uses the Velvet Fine Art media setting, feed with `--source rear`) · `glossy` Photo Paper Glossy · `pqij` Photo Quality Ink Jet | `pgpp` |
| `--size` | `4x6` `5x7` `8x10` `letter` `a4` `13x19` `a3` `a5` `a6` `legal` `4x7` `postcard` `3.5x5` | `4x6` |
| `--borderless` | uses the borderless version of the size; not every size has one | off |
| `--quality` | `best` · `high` · `standard`; if a paper doesn't offer the one you pick, the next level down is used | `best` |
| `--mode` | `auto` · `color` · `icc` · `bw` (see below) | `auto` |
| `--fit` | `fill` crops to fill the page · `contain` keeps the whole image with a white border | `fill` |
| `--intent` | `relative` (colorimetric + black-point compensation) · `perceptual`. Applies to icc/bw modes; the TUI asks | `relative` |
| `--look` | `natural` · `vivid`: an approximation of EPSON Vivid for ICC modes (saturation +18%, gentle S-curve, +3% brightness, applied before the ICC conversion so the profile stays accurate). Tuned by eye, not measured against the printer's Vivid | `natural` |
| `--shadows S` | shadow-only lift: `0.5` light, `1` medium, `1.5` strong. Curve y = x + S·x·(1−x)⁴, so black, midtones and highlights barely move. Use it when dark areas block up on paper; the TUI asks | `0` |
| `--lift G` | midtone brightness lift before printing (gamma: 1.05 slight, 1.10 moderate, 1.15 strong). Use it when prints look darker than the screen; the TUI asks | `1.0` |
| `--source` | `cassette1` · `cassette2` · `rear` · `auto` | photo sizes: cassette1, larger: cassette2 |
| `--preview` | opens a soft proof (ICC modes: paper profile → screen, paper white simulated) and asks before printing; the TUI offers it by default | off |
| `--copies N`, `--codec rhv2\|rle`, `--dry-run`, `--yes` | | |

## Colour modes

| Mode | What happens | Use for |
|---|---|---|
| `color` | The sRGB image is sent as-is and the printer's EPSON Vivid colour is switched on | Colour photos. This preferred in side-by-side colour tests. |
| `bw` | The image is converted to the paper's Epson ICC profile and printer colour is switched off | Black-and-white. Preferred in side-by-side B&W tests. |
| `icc` | Same as `bw`, for colour images | Soft-proofed work from darktable, where the ICC conversion is your only colour step |
| `auto` | Picks `bw` if the image is close to neutral (average saturation under 6%), otherwise `color` | Default |

The ICC profiles are in `~/.local/share/icc/`. Images without an embedded profile are treated as sRGB.
If you've already converted to the paper profile in darktable, export as sRGB with the conversion
done, or use `et8550_prn.py --cm nca` directly (see Low level).

### Prints darker than the screen?
The ICC conversion itself barely darkens anything. On Premium Glossy, skin tones lose about 1 L* in
either intent. A print that looks darker usually has one of these causes:
1. The monitor is brighter than the light the print is viewed under. This is the usual cause:
   ~120 cd/m² is the print-matching standard, and laptop and desktop panels are often 250+.
2. The comparison is against EPSON Vivid, which deliberately brightens and saturates.
3. The print is still drying. Glossy prints darken slightly over the first hour.
If the *shadows* specifically print too dark, use `--shadows 1`. It raises dark tones by about 6 L* and midtones by about 2. Note that `--look vivid` deepens shadows slightly (S-curve).
Fix 1 at the monitor (calibrate to about 100–120 cd/m²), or use `--lift 1.05–1.10` to brighten the
print to match.

## Loading paper

| Paper | Load in |
|---|---|
| 4x6, 5x7, 3.5x5 | Cassette 1 (photo tray, the upper one) |
| Letter, A4, 8x10 | Cassette 2 (main) |
| 13x19 / A3+, thick fine art, film | Rear feed: `--source rear`. One sheet, printable side up (toward the printer front). |

Load glossy side down. Check the paper isn't curled, because curled paper can drag on the print head
and leave smears.

## What happens when you run it

1. **Prepare the image:** it is rotated to fit the page, resized with Lanczos, colour-converted for the
   chosen mode, and cropped or padded to the exact page size in pixels (for example 4x6 =
   2712×4152 @ 720 dpi). The result is saved as
   `$ET8550_OUTDIR (default ~/Pictures/et8550)/<name>_<paper>_<size>_<mode>.tif`.
2. **Build the job:** `et8550_prn.py` writes the printer job (`.prn`), compressed with our own RHV2
   encoder.
3. **Check the job:** the page size, paper type, quality and colour settings in the job are compared
   with the values in `paper_tables.py`. If any of them is wrong, nothing is printed.
4. **Send:** the job goes to CUPS queue `EPSON-ET-8550-escpr2` as `-o raw`. The `.prn` file is kept, so
   you can reprint with `lp -d EPSON-ET-8550-escpr2 -o raw FILE.prn`.

## Troubleshooting

| Symptom | Do this |
|---|---|
| Smear in the same place on every print | Run Settings → Maintenance → Paper Guide Cleaning with plain Letter paper until a sheet comes out clean |
| Fine streaks or banding | Run a nozzle check from the printer menu, then a head clean |
| Printer rejects the job or prints garbage | Try `--codec rle`. If RLE works, the problem is in the compression; if RLE also fails, it's in the job headers. Send me both `.prn` files. |
| Colour looks wrong | Check `--mode` and `--paper`. ICC-mode prints only look right with the matching paper profile. |
| "size … not supported" | That size has no borderless version. Drop `--borderless`. |
| Queue stuck | `lpstat -W not-completed -o`, `cancel -a EPSON-ET-8550-escpr2` |

Remember that CUPS saying the job was accepted only means it reached the printer. Always look at
the print itself.

## Low level

`et8550_prn.py IMAGE -o OUT.prn --paper <EPSON size> --media <EPSON media> --cm vivid|nca|printer --codec rhv2|rle [--fit] [--verify]`.
Run `--list` for every Epson size and media name (34 sizes, 25 media and quality combinations).
`--verify` decodes every band of the finished job and compares it with the source image.

## Status

The settings that have been proven on paper: 4x6 bordered, Premium Glossy, Best, Vivid. Every other
size, paper and borderless combination matches Epson's own filter byte for byte but hasn't been
printed yet. When a new combination prints correctly, mark it in `CAPABILITIES.md`.
