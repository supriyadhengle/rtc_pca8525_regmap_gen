# Datasheets

Vendor datasheets are copyrighted (for example "© NXP B.V. All rights reserved"), so they are **not stored in git**. To use one:

1. Download it from the link below.
2. Save it in `input/` under the file name given here. `.gitignore` ignores `*.pdf`.

You only need the PDF to extract a new register map. If `input/<CHIP>.yml` already exists, `source/generate.py` uses that file and doesn't need the PDF.

| Chip | Vendor | Document | Revision | File name in `input/` | Register map | Link |
|------|--------|----------|----------|-----------------------|--------------|------|
| PCA8525 | NXP | Product data sheet: Extended Temperature RTC IC with I2C Interface and Temperature Compensation | Rev. 1.3, 24 July 2026 | `PCA8525.pdf` | `input/PCA8525.yml` | https://www.nxp.com/docs/en/data-sheet/PCA8525.pdf |

## Adding a chip

1. Add a row to the table: chip, vendor, exact revision and date, and the link.
2. Put the PDF in `input/` and run `python3 source/generate.py --extract-only input/<CHIP>.pdf`.
3. Copy `output/<chip>/<CHIP>.yml` to `input/<CHIP>.yml` and review it against the datasheet. Set the "Review status" line at the top of the file.
4. Commit the `.yml`, not the PDF.

## When a new datasheet revision comes out

1. Download it and extract it again with `--extract-only`.
2. Compare the new extracted `.yml` with `input/<CHIP>.yml`, for example with `diff`.
3. Bring the changes across, then update the revision in this table.
