#!/usr/bin/env python3
"""Generate C register headers and a draft I2C driver from register tables.

Run from anywhere:

    python3 source/generate.py                     # every file in input/
    python3 source/generate.py input/PCA8525.pdf   # one data sheet
    python3 source/generate.py --check             # validate only

Folders (next to this source/ folder, can be changed with options):
    input/      data sheets (*.pdf) and/or register descriptions (*.yml, *.yaml, *.csv);
                files starting with _ are skipped. If both PCA8525.pdf and PCA8525.yml
                exist, the .yml (your corrected version) is used.
    templates/  C templates (*.j2); each one becomes <name> in output/<chip>/,
                e.g. drv.c.j2 -> output/pca8525/drv.c
    output/     results, one sub-folder per chip: output/pca8525/...
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from loader import load
from model import Device, RegMapError, Register, c_ident
from yml_writer import to_yml

VERSION = "0.3.0"
ROOT = Path(__file__).resolve().parent.parent
INPUT_TYPES = (".pdf", ".yml", ".yaml", ".csv")
YML_TYPES = (".yml", ".yaml", ".csv")


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------
def output_name(dev: Device, template: Path) -> str:
    """drv.c.j2 -> drv.c (the chip name is the output folder: output/pca8525/drv.c)"""
    return template.name[:-3]


def render_all(dev: Device, template_dir: Path, src_name: str) -> dict[str, str]:
    templates = sorted(template_dir.glob("*.j2"))
    if not templates:
        raise RegMapError(f"no *.j2 templates found in {template_dir}")

    P = dev.ident
    suffix = "UL" if dev.reg_width == 32 else "u"

    def hexv(v: int) -> str:  # register value, e.g. 0x0Du
        return f"0x{v:0{dev.hex_digits}X}{suffix}"

    def hexa(v: int) -> str:  # register address, e.g. 0x2Eu
        return f"0x{v:0{dev.addr_hex_digits}X}u"

    def acc(r: Register) -> str:  # access flags for the driver table
        parts = ([f"{P}_ACC_R"] if r.readable else []) + ([f"{P}_ACC_W"] if r.writable else [])
        return "(" + " | ".join(parts) + ")"

    # column widths so the #defines line up
    w_reg = max(len(f"{P}_REG_{r.ident}") for r in dev.registers) + 1
    w_fld = 0
    example_field = f"{P}_<REG>_<FIELD>"
    for r in dev.registers:
        w_fld = max(w_fld, len(f"{P}_{r.ident}_RESERVED_MASK"))
        for f in r.defined_fields:
            w_fld = max(w_fld, len(f"{P}_{r.ident}_{f.ident}_MASK"))
            for e in f.enum:
                w_fld = max(w_fld, len(f"{P}_{r.ident}_{f.ident}_VAL_{c_ident(e)}"))
            if example_field.endswith("<FIELD>"):
                example_field = f"{P}_{r.ident}_{f.ident}"

    names = {t.name: output_name(dev, t) for t in templates}
    context = dict(
        dev=dev, P=P, p=P.lower(), T=dev.c_type, AT=dev.addr_c_type,
        version=VERSION, src=src_name,
        hexv=hexv, hexa=hexa, acc=acc, ident=c_ident,
        w_reg=w_reg, w_fld=w_fld + 1, example_field=example_field,
        # file names the templates #include
        regs_header=names.get("regs.h.j2", "regs.h"),
        drv_header=names.get("drv.h.j2", "drv.h"),
    )

    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True,
        undefined=StrictUndefined, autoescape=False,
    )
    env.filters["pad"] = lambda s, w: str(s).ljust(w)

    out = {}
    for t in templates:
        fname = names[t.name]
        out[fname] = env.get_template(t.name).render(fname=fname, guard=f"{P}_{c_ident(fname)}", **context)
    return out


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def find_inputs(paths: list[str], input_dir: Path) -> list[Path]:
    if paths:
        return [Path(p) for p in paths]
    files = sorted(p for p in input_dir.iterdir()
                   if p.suffix.lower() in INPUT_TYPES and not p.name.startswith("_"))
    if not files:
        raise RegMapError(f"no input files (*.pdf, *.yml, *.yaml, *.csv) in {input_dir}")
    # a hand-corrected .yml wins over the PDF with the same name
    corrected = {p.stem.lower() for p in files if p.suffix.lower() in YML_TYPES}
    result = []
    for p in files:
        if p.suffix.lower() == ".pdf" and p.stem.lower() in corrected:
            print(f"(skipping {p.name}: using {p.stem}.yml from the input folder instead)")
            continue
        result.append(p)
    return result


def extract_pdf(path: Path, args):
    """Read the register table from a PDF and save it as an editable .yml."""
    from pdf_extract import extract  # needs pdfplumber; only imported for PDFs

    print("  reading register table from PDF ...")
    try:
        res = extract(path)
    except RegMapError:
        raise
    except Exception as exc:  # damaged/encrypted PDF, unexpected layout
        raise RegMapError(f"cannot read {path.name}: {type(exc).__name__}: {exc}") from exc
    dev = res.device
    out_dir = args.output / dev.ident.lower()
    out_dir.mkdir(parents=True, exist_ok=True)
    yml_path = out_dir / f"{path.stem}.yml"
    header = [
        f"Register map extracted from {path.name} by rtc_pca8525_regmap_gen {VERSION}.",
        "CHECK THIS FILE against the data sheet. To correct it, copy it into the",
        f"input/ folder as {path.stem}.yml and edit it there; that file is then used",
        "instead of the PDF.",
    ]
    if res.notes:
        header += ["", "Extraction notes:"] + [f"  - {n}" for n in res.notes]
    yml_path.write_text(to_yml(dev, header), encoding="utf-8")
    print(f"  extracted {len(dev.registers)} registers -> {yml_path}")
    for n in res.notes:
        print(f"  note: {n}")
    # Re-load through the normal loader so the .yml and the C code always match.
    dev = load(yml_path)
    return None if args.extract_only else dev


def process(path: Path, args) -> bool:
    print(f"\n== {path.name}")
    try:
        if path.suffix.lower() == ".pdf":
            dev = extract_pdf(path, args)
            if dev is None:
                return True  # --extract-only
        else:
            dev = load(path)
        warnings = dev.validate()
    except (RegMapError, OSError) as exc:
        print(f"  ERROR: {exc}".replace("\n", "\n  ERROR: "))
        return False

    for w in warnings:
        print(f"  warning: {w}")
    if warnings and args.strict:
        print("  ERROR: warnings treated as errors (--strict)")
        return False

    nfields = sum(len(r.defined_fields) for r in dev.registers)
    print(f"  {dev.name}: {len(dev.registers)} registers, {nfields} fields, I2C 0x{dev.i2c_address:02X}")
    if args.check:
        return True

    try:
        files = render_all(dev, args.templates, path.name)
    except Exception as exc:  # template errors: show them clearly
        print(f"  ERROR in template: {exc}")
        return False

    out_dir = args.output / dev.ident.lower()
    out_dir.mkdir(parents=True, exist_ok=True)
    for fname, text in files.items():
        (out_dir / fname).write_text(text, encoding="utf-8")
        print(f"  wrote {out_dir / fname}")
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Generate C register header + draft I2C driver.")
    ap.add_argument("files", nargs="*", help="input files (default: everything in the input folder)")
    ap.add_argument("--input", type=Path, default=ROOT / "input", help="input folder")
    ap.add_argument("--templates", type=Path, default=ROOT / "templates", help="template folder")
    ap.add_argument("--output", type=Path, default=ROOT / "output", help="output folder")
    ap.add_argument("--check", action="store_true", help="only validate, write nothing")
    ap.add_argument("--strict", action="store_true", help="treat warnings as errors")
    ap.add_argument("--extract-only", action="store_true", help="PDF input: only write the extracted .yml")
    args = ap.parse_args(argv)

    try:
        inputs = find_inputs(args.files, args.input)
    except (RegMapError, OSError) as exc:
        print(f"ERROR: {exc}")
        return 1

    results = [process(p, args) for p in inputs]
    ok = sum(results)
    print(f"\nDone: {ok} of {len(results)} file(s) OK" + ("" if args.check else f", output in {args.output}"))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
