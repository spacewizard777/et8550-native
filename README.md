# et8550-native

Native Linux photo printing for the **Epson EcoTank ET-8550** at the Windows driver's 720 dpi, with full
colour management. It needs no Windows, no VM, and no Epson closed-source code at print time.

- **Pure-Python RHV2 encoder and decoder.** RHV2 is the band compression used by Epson's ESC/P-R
  drivers. It is documented here for the first time as far as I know ([docs/BAND-FORMAT.md](docs/BAND-FORMAT.md)).
- **Byte-identical framing.** Job and page headers match what Epson's own drivers emit: 720 dpi, the
  media and quality IDs, page geometry, and the colour mode.
- **True ICC printing.** "No Color Adjustment" mode switches the printer's colour processing off, so
  your ICC conversion (darktable, ImageMagick, etc.) is the only colour transform. Or use EPSON Vivid
  on sRGB.
- Companion tool: [dneg](https://github.com/spacewizard777/dneg), digital negatives for cyanotype and Pt/Pd, printed on film through this driver.
- **34 paper sizes** (12 borderless) and **25 media/quality combinations**, generated from Epson's
  filter.

> Status: early, but already used for real prints. See [docs/CAPABILITIES.md](docs/CAPABILITIES.md) for
> what has been proven on paper and what is still open, such as paper-source selection.

## Requirements
- Linux with CUPS, plus a raw-capable queue for the printer (any queue accepts `lp -o raw`).
- Python ≥ 3.9, plus Pillow for image input.
- ImageMagick 7 (`magick`) and, optionally, [gum](https://github.com/charmbracelet/gum) for the TUI.
- Epson's ICC profiles for your papers, if you use the ICC modes. They are not included (Epson
  copyright); get them from Epson's site.

## Quick start
```bash
git clone https://github.com/spacewizard777/et8550-native && cd et8550-native
ln -s "$PWD/et8550-native" ~/.local/bin/
export ET8550_QUEUE=EPSON-ET-8550   # your CUPS queue name
et8550-native                        # guided TUI
et8550-native photo.jpg --dry-run    # build and verify only
et8550-native scan.tif --paper velvet --size letter --mode icc
```
Full usage: [docs/OPERATOR-GUIDE.md](docs/OPERATOR-GUIDE.md).

| Environment variable | Default |
|---|---|
| `ET8550_QUEUE` | `EPSON-ET-8550-escpr2` |
| `ET8550_ICCDIR` | `~/.local/share/icc` |
| `ET8550_OUTDIR` | `~/Pictures/et8550` |

Low level: `python3 et8550_prn.py IMAGE -o job.prn --paper T4X6FULL --media PLATINA_HIGH --cm nca --fit`
then `lp -o raw job.prn`.

## Tests
```bash
python3 -m unittest discover -s tests -v
```
These run without a printer. `tools/conformance.py` additionally compares the encoder against Epson's
filter, if `epson-inkjet-printer-escpr2` is installed.

## How it was made (clean-room)
The format was derived only from:
1. Wire captures of jobs from the Windows driver.
2. The GPL-licensed parts of `epson-inkjet-printer-escpr2`.
3. Running Epson's Linux filter as a black box: known pixels in, bytes out.

Epson's proprietary library was not disassembled or decompiled. No Epson code or data files are
included in this repository.

## Disclaimer
Not affiliated with or endorsed by Seiko Epson. "Epson" and "EcoTank" are trademarks of Seiko Epson
Corporation. Sending malformed data to a printer is at your own risk. Use `--dry-run` and the built-in
job verification.

## License
MIT. See [LICENSE](LICENSE).

## Printing from a phone

`relay/` is a small web app that lets a phone print through et8550-native (shadow lift, 720 dpi, proof first) instead of the printer's built-in AirPrint path. See [relay/README.md](relay/README.md).
