# rtc_pca8525_regmap_gen

You put a chip's datasheet PDF into `input/` and run one script. You get a C register header and a first-draft I2C read/write driver.

```
rtc_pca8525_regmap_gen/
├── source/         Python code — run generate.py
│   ├── generate.py     main script
│   ├── pdf_extract.py  reads the register table from the PDF
│   ├── loader.py       reads .yml / .csv
│   ├── model.py        register model + checks
│   └── yml_writer.py   writes the extracted map as .yml
├── docs/
│   └── datasheets.md   which datasheet (link + revision) each chip comes from
├── input/          register maps (*.yml) and, locally only, datasheets (*.pdf)
│   ├── PCA8525.yml     PCA8525 register map — in git, used to generate the code
│   ├── PCA8525.pdf     datasheet — NOT in git, download it (see docs/datasheets.md)
│   └── _template.yml   blank template (files starting with _ are skipped)
├── templates/      C templates — edit these to change the generated code
│   ├── regs.h.j2       -> output/<chip>/regs.h
│   ├── drv.h.j2        -> output/<chip>/drv.h
│   └── drv.c.j2        -> output/<chip>/drv.c
├── output/         created when you run the script (not in git), one folder per chip
│   └── pca8525/
│       ├── PCA8525.yml     register map read from the PDF (check this!)
│       ├── regs.h
│       ├── drv.h
│       └── drv.c
├── requirements.txt
└── .gitignore      ignores .venv/, output/, *.pdf, caches
```

## Setup (macOS, once)

```bash
cd ~/Downloads/rtc_pca8525_regmap_gen
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run

```bash
source .venv/bin/activate                       # once per Terminal window
python3 source/generate.py                     # every PDF / yml in input/
python3 source/generate.py input/PCA8525.pdf   # one datasheet
python3 source/generate.py ~/Downloads/XYZ.pdf # a PDF anywhere
python3 source/generate.py --extract-only      # only read the PDF, write the .yml
```

Other folders: `--input DIR`, `--templates DIR`, `--output DIR`.

## Datasheets and git

Vendor datasheets are copyrighted, so `*.pdf` is ignored by git. What goes into git is the register map `input/<CHIP>.yml`. It is small, it is your reviewed work, and anyone can generate the code from it without the PDF. `docs/datasheets.md` records the link and the exact revision each `.yml` was made from.

## What happens with a PDF

1. The script finds the "Register overview" table and reads every register: address, name, reset value and bit fields. The table may continue over several pages.
2. From the text it also reads:
   - the I2C target address
   - "write only" and "read only" registers
   - flags that are cleared by writing 0
   - alternate layouts such as the 24-hour mode of the hour registers (these become extra `*_24H` macros)
3. The result is saved as `output/<chip>/<CHIP>.yml`. At the top of that file is a list of notes: things that were guessed or repaired, for example a table row split by a page break.
4. The `.h` and `.c` files are generated from that `.yml`.

**Always check the extracted `.yml` against the datasheet.** Then:

1. Copy `output/<chip>/<CHIP>.yml` to `input/<CHIP>.yml`.
2. Review it and fix it there. Set the "Review status" line at the top.
3. Commit it. A `.yml` in `input/` with the same name as the PDF is used **instead of** the PDF, so your corrections stay.

For PCA8525 this is already done: `input/PCA8525.yml` exists, so the script uses it and doesn't read the PDF.

## Limits

- The PDF reader is built for the **NXP register-overview layout**: one table with Address, Register name, Bit 7…0 and Reset value columns. Other vendors (TI, Infineon, ST, …) lay out their tables differently. For those, write the `.yml` by hand from `input/_template.yml`, or extend `pdf_extract.py`.
- Scanned PDFs (images without text) can't be read.
- Values the datasheet leaves undefined (`X`, `Random`) get no reset value.

## Templates

Every `*.j2` in `templates/` is rendered once per chip and saved as `output/<chip>/<name without .j2>` (e.g. `drv.c.j2` → `output/pca8525/drv.c`). Edit them to change coding style, types or naming, or add a new `.j2` file for an extra output.
