"""Extract a register map from a datasheet PDF.

Works on the common NXP layout: a "Register overview" table with the columns

    Address | Register name | Bit 7 6 5 4 3 2 1 0 | Reset value | Reference

where multi-bit fields are merged cells across the bit columns. Other vendors
use other layouts; the result is always written to a .yml file so it can be
reviewed and corrected by hand.

What is read from the PDF:
  * device name and document revision (first page)
  * I2C target address ("target/slave address is 1010 001", "... is 51h")
  * all registers: address, name, reset value, bit fields
  * reserved bits ("-", "R", "T", "X")
  * alternate layouts such as "HOURS (0 to 23) in 24-hour mode" -> overlay field
  * access hints from the text: "write only" / "read only" registers,
    flags that are "cleared by writing logic 0"
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from model import Device, Field, RegMapError, Register

RESERVED_SYMBOLS = {"", "-", "R", "T", "X", "RESERVED", "RSVD", "N/A"}
ADDR_RE = re.compile(r"^\s*(?:0x)?([0-9A-Fa-f]{2,4})\s*h?\s*$")


@dataclass
class ExtractResult:
    device: Device
    notes: List[str] = dc_field(default_factory=list)  # things the user should check


# ---------------------------------------------------------------- text helpers
def _clean_symbol(raw: Optional[str]) -> str:
    """'100TH_ S_DIS' -> '100TH_S_DIS', 'SMBUS_\\nTIMEOUT' -> 'SMBUS_TIMEOUT'."""
    if raw is None:
        return ""
    s = raw.replace("\n", " ").strip()
    s = re.sub(r"_\s+", "_", s)
    s = re.sub(r"\s+_", "_", s)
    return s


def _split_symbol(text: str) -> Tuple[str, str, Optional[Tuple[int, int]]]:
    """'SECONDS (0 to 59)' -> ('SECONDS', 'range 0 to 59', None)
       'OSFE[1:0]'         -> ('OSFE', '', (1, 0))
       'HOURS (0 to 23) in 24-hour mode' -> ('HOURS', 'range 0 to 23 in 24-hour mode', None)
    """
    m = re.match(r"^([A-Za-z0-9_]+)\s*(?:\[(\d+):(\d+)\])?\s*(.*)$", text)
    if not m:
        return text, "", None
    name, hi, lo, rest = m.groups()
    bits = (int(hi), int(lo)) if hi is not None else None
    rest = rest.strip()
    rng = re.match(r"^\((.*?)\)\s*(.*)$", rest)
    if rng:
        rest = f"range {rng.group(1)} {rng.group(2)}".strip()
    return name, rest, bits


def _parse_reset(raw: Optional[str]) -> Optional[int]:
    if not raw:
        return None
    first = raw.strip().splitlines()[0].strip()
    bits = first.replace(" ", "")
    if re.fullmatch(r"[01]+", bits):
        return int(bits, 2)
    m = re.fullmatch(r"(?:0x)?([0-9A-Fa-f]+)h?", first)
    if m and not re.fullmatch(r"[01Xx ]+", first):
        return int(m.group(1), 16)
    return None  # 'Random', '000X 1000', ...


# ------------------------------------------------------------- PDF reading
def _page_texts(pdf_path: Path) -> List[str]:
    import pypdfium2 as pdfium  # installed together with pdfplumber

    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        return [doc[i].get_textpage().get_text_range().replace("\r", "") for i in range(len(doc))]
    finally:
        doc.close()


def _find_table_pages(texts: List[str]) -> List[int]:
    """Pages holding the register overview table (skips table-of-contents pages)."""
    pages = []
    for i, t in enumerate(texts):
        if re.search(r"Register (overview|map|summary)", t, re.I) and \
           re.search(r"^\s*[0-9A-F]{2}h\s+\S+", t, re.M) and \
           re.search(r"Reset", t, re.I) and "...." not in t:
            pages.append(i)
    return pages


def _column_map(table: List[List[Optional[str]]]) -> Optional[dict]:
    """Find address/name/bit/reset columns from the two header rows."""
    if len(table) < 3:
        return None
    head = [(c or "").replace("\n", " ").strip().lower() for c in table[0]]
    addr = next((i for i, c in enumerate(head) if c.startswith("addr")), None)
    name = next((i for i, c in enumerate(head) if "name" in c or c == "register"), None)
    reset = next((i for i, c in enumerate(head) if c.startswith("reset") or c == "default"), None)
    if addr is None or name is None:
        return None
    # bit numbers are in the first or second header row
    bitcols: Dict[int, int] = {}
    for row in table[:2]:
        for i, c in enumerate(row):
            c = (c or "").strip()
            if re.fullmatch(r"\d{1,2}", c) and i not in (addr, name, reset):
                bitcols[i] = int(c)
    if len(bitcols) not in (8, 16, 32):
        return None
    return {"addr": addr, "name": name, "reset": reset, "bits": dict(sorted(bitcols.items()))}


def _row_fields(row, cols, start_text_tokens: Optional[List[str]] = None):
    """Turn the bit cells of one row into [(msb, lsb, text)].

    A cell with text owns itself and all following None cells (merged cells).
    Leading None cells are filled from start_text_tokens when given (used for
    rows whose first cells were lost at a page break).
    """
    items = list(cols["bits"].items())  # [(col, bit)], bit descending
    spans: List[List] = []
    tokens = list(start_text_tokens or [])
    for col, bit in items:
        cell = row[col] if col < len(row) else None
        if cell is None and not spans and tokens:
            cell = tokens.pop(0)
        if cell is None:
            if spans:
                spans[-1][1] = bit  # extend merged cell
            continue
        spans.append([bit, bit, _clean_symbol(cell)])
    return [(a, b, t) for a, b, t in spans]


def _text_rows(texts: List[str]) -> Dict[int, Tuple[str, List[str]]]:
    """addr -> (name, tokens after the name) from the plain text of the table pages."""
    out = {}
    for t in texts:
        for line in t.splitlines():
            m = re.match(r"^([0-9A-F]{2,4})h\s+(\S+)\s+(.*)$", line.strip())
            if m:
                out[int(m.group(1), 16)] = (m.group(2), m.group(3).split())
    return out


# ------------------------------------------------------------ main extract
def extract(pdf_path: str | Path) -> ExtractResult:
    try:
        import pdfplumber
    except ImportError:  # pragma: no cover
        raise RegMapError("pdfplumber is not installed: pip install -r requirements.txt")

    pdf_path = Path(pdf_path)
    texts = _page_texts(pdf_path)
    full = "\n".join(texts)
    notes: List[str] = []

    pages = _find_table_pages(texts)
    if not pages:
        raise RegMapError(
            f"{pdf_path.name}: no 'Register overview' table found. This extractor knows the NXP "
            "layout; for other data sheets write the .yml by hand (see input/_template.yml)."
        )

    table_text_rows = _text_rows([texts[i] for i in pages])
    registers: Dict[int, Register] = {}
    reg_width = None
    last_reg: Optional[Register] = None

    with pdfplumber.open(str(pdf_path)) as pdf:
        for pi in pages:
            for table in pdf.pages[pi].extract_tables():
                cols = _column_map(table)
                if not cols:
                    continue
                reg_width = reg_width or len(cols["bits"])
                for row in table[2:]:
                    addr_cell = (row[cols["addr"]] or "").strip()
                    name_cell = _clean_symbol(row[cols["name"]])
                    bit_cells = [row[c] for c in cols["bits"]]
                    if not any(c for c in bit_cells):
                        continue  # section heading row ("Control registers")
                    m = ADDR_RE.match(addr_cell)
                    if m:
                        addr = int(m.group(1), 16)
                        tokens = None
                    else:
                        # No address: either an alternate layout of the previous
                        # register, or a row whose first cells were lost.
                        joined = " ".join(_clean_symbol(c) for c in bit_cells if c)
                        norm = re.sub(r"\s+", " ", joined)
                        nxt = min((a for a in table_text_rows if a not in registers and
                                   (last_reg is None or a > last_reg.address)), default=None)
                        if nxt is not None and norm and norm in " ".join(table_text_rows[nxt][1]):
                            # the row belongs to the next register in the text: its
                            # address/name cells were lost (page break)
                            addr = nxt
                            name_cell, all_tokens = table_text_rows[addr]
                            lead = next(i for i, c in enumerate(bit_cells) if c)  # lost leading cells
                            tokens = all_tokens[:lead]
                            notes.append(f"0x{addr:02X} {name_cell}: row was split by a page break, "
                                         "rebuilt from page text - please check")
                        elif last_reg is not None and re.search(r"\bmode\b", norm, re.I):
                            _add_overlay(last_reg, _row_fields(row, cols), notes)
                            continue
                        else:
                            if norm:
                                notes.append(f"page {pi + 1}: skipped a table row without address: {norm!r}")
                            continue
                    if addr in registers:
                        continue
                    reg = Register(name=name_cell or f"REG_{addr:02X}", address=addr,
                                   reset=_parse_reset(row[cols["reset"]]) if cols["reset"] is not None else None)
                    raw_reset = (row[cols["reset"]] or "").strip() if cols["reset"] is not None else ""
                    if reg.reset is None and raw_reset:
                        reg.description = f"reset value in data sheet: {raw_reset.splitlines()[0]}"
                    for msb, lsb, text in _row_fields(row, cols, tokens):
                        f = _make_field(reg, msb, lsb, text, notes)
                        prev = reg.fields[-1] if reg.fields else None
                        if f.reserved and prev is not None and prev.reserved and prev.lsb == f.msb + 1:
                            prev.lsb = f.lsb  # merge neighbouring unused bits
                        else:
                            reg.fields.append(f)
                    registers[addr] = reg
                    last_reg = reg

    if not registers:
        raise RegMapError(f"{pdf_path.name}: register table found on pages {[p + 1 for p in pages]} "
                          "but no rows could be read")

    regs = [registers[a] for a in sorted(registers)]
    _apply_access_hints(regs, full, notes)
    _check_text_vs_table(regs, table_text_rows, notes)

    name, source = _device_name(texts[0], pdf_path)
    i2c = _i2c_address(full)
    if i2c is None:
        notes.append("I2C address not found in the text - set device.i2c_address in the .yml")
        i2c = 0x08
    dev = Device(
        name=name, prefix=re.sub(r"[^A-Za-z0-9_]", "_", name), i2c_address=i2c,
        reg_width=reg_width or 8, addr_width=8 if max(registers) <= 0xFF else 16,
        auto_increment=bool(re.search(r"auto-?\s?increment", full, re.I)),
        description=_subtitle(texts[0]), source=source, registers=regs,
    )
    return ExtractResult(dev, notes)


def _make_field(reg: Register, msb: int, lsb: int, text: str, notes: List[str]) -> Field:
    if text.upper() in RESERVED_SYMBOLS:
        return Field(name=text or "-", msb=msb, lsb=lsb, reserved=True)
    name, desc, bits = _split_symbol(text)
    if bits and (bits[0] - bits[1]) != (msb - lsb):
        notes.append(f"0x{reg.address:02X} {reg.name}.{name}: label says [{bits[0]}:{bits[1]}] "
                     f"but table spans bits {msb}:{lsb}")
    if bits and bits != (msb, lsb):
        desc = (f"[{bits[0]}:{bits[1]}] " + desc).strip()  # e.g. AO[15:8] of a 16-bit value
    return Field(name=name, msb=msb, lsb=lsb, description=desc)


def _add_overlay(reg: Register, spans, notes: List[str]) -> None:
    for msb, lsb, text in spans:
        name, desc, _ = _split_symbol(text)
        if not name or name.upper() in RESERVED_SYMBOLS:
            continue
        mode = re.search(r"(\d+)-hour", desc)
        suffix = f"_{mode.group(1)}H" if mode else "_ALT"
        existing = {f.name for f in reg.fields}
        new_name = name + suffix if name in existing else name
        reg.fields.append(Field(name=new_name, msb=msb, lsb=lsb, description=desc, overlay=True))
        notes.append(f"0x{reg.address:02X} {reg.name}: alternate layout {new_name} bits {msb}:{lsb} ({desc})")


# --------------------------------------------------------- text heuristics
def _sentences(full: str) -> List[str]:
    """Split into sentences; headings, table captions and table rows end a sentence too."""
    blocks = re.split(r"\n(?=\s*(?:\d+(?:\.\d+)+\s+[A-Z]|Table \d+\.|Bit\b|[0-9A-F]{2}h\s))", full)
    out: List[str] = []
    for b in blocks:
        flat = re.sub(r"\s+", " ", b)
        out += [s for s in re.split(r"(?<=[.;])\s+", flat) if len(s) < 400]
    return out


def _apply_access_hints(regs: List[Register], full: str, notes: List[str]) -> None:
    by_name = {r.name.lower(): r for r in regs}
    by_addr = {r.address: r for r in regs}
    for s in _sentences(full):
        low = s.lower()
        kind = "wo" if re.search(r"write[- ]only", low) else "ro" if re.search(r"read[- ]only", low) else None
        if not kind:
            continue
        hit = [r for n, r in by_name.items() if re.search(rf"\b{re.escape(n)}\b", low)]
        hit += [by_addr[int(a, 16)] for a in re.findall(r"\b([0-9a-f]{2})h\b", low) if int(a, 16) in by_addr]
        for r in {id(x): x for x in hit}.values():
            if r.access != kind:
                r.access = kind
                notes.append(f"0x{r.address:02X} {r.name}: access '{kind}' from text: \"{s.strip()[:90]}\"")

    # Flags: "<bit> <NAME> 0 No ...\n1 Flag set when ..."
    flags = set(re.findall(r"\b\d+\s+([A-Z][A-Z0-9_]+)\s+0\s+[^\n]*\n\s*1\s+Flag set", full))
    if flags and re.search(r"cleared by writing (?:a )?logic 0|writing a logic 0", full, re.I):
        for r in regs:
            for f in r.fields:
                if f.name in flags and not f.reserved and r.access == "rw":
                    f.access = "w0c"
        notes.append("write-0-to-clear flags: " + ", ".join(sorted(flags)))


def _check_text_vs_table(regs: List[Register], text_rows, notes: List[str]) -> None:
    have = {r.address for r in regs}
    for a, (n, _) in sorted(text_rows.items()):
        if a not in have:
            notes.append(f"0x{a:02X} {n}: listed in the text but not read from the table")


def _i2c_address(full: str) -> Optional[int]:
    flat = re.sub(r"\s+", " ", full)
    m = re.search(r"(?:target|slave|device) address (?:is|=|:)?\s*([01]{4} ?[01]{3})\b", flat, re.I)
    if m:
        return int(m.group(1).replace(" ", ""), 2)
    m = re.search(r"(?:target|slave|device) address (?:is|=|:)?\s*(?:0x([0-9A-F]{2})|([0-9A-F]{2})h)\b", flat, re.I)
    if m:
        v = int(m.group(1) or m.group(2), 16)
        return v >> 1 if v > 0x7F else v
    return None


def _device_name(first_page: str, pdf_path: Path) -> Tuple[str, str]:
    lines = [l.strip() for l in first_page.splitlines() if l.strip()]
    name = lines[0].split()[0] if lines else pdf_path.stem
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_\-]*", name):
        name = re.sub(r"[^A-Za-z0-9_]", "_", pdf_path.stem)
    rev = re.search(r"Rev\.?\s*([\d.]+)\s*[—–-]\s*([^\n]+?)(?:\s+Product data sheet|\n|$)", first_page)
    source = f"{name} data sheet" + (f" Rev. {rev.group(1)}, {rev.group(2).strip()}" if rev else "")
    return name, source


def _subtitle(first_page: str) -> str:
    lines = [l.strip() for l in first_page.splitlines() if l.strip()]
    sub = []
    for l in lines[1:4]:
        if l.startswith("Rev"):
            break
        sub.append(l)
    return " ".join(sub)
