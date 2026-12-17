"""Write a Device back to the .yml input format (readable, one field per line)."""
from __future__ import annotations

from typing import List

from model import Device

_PLAIN = __import__("re").compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def _q(s: str) -> str:
    """Quote a YAML scalar unless it is a plain identifier (keeps 12_24 a string)."""
    s = str(s)
    if _PLAIN.match(s) and s.lower() not in ("yes", "no", "true", "false", "on", "off", "null", "y", "n"):
        return s
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def to_yml(dev: Device, header: List[str] = ()) -> str:
    hx = dev.hex_digits
    ax = dev.addr_hex_digits
    out: List[str] = [f"# {line}" if line else "#" for line in header]
    if header:
        out.append("")
    out += [
        "device:",
        f"  name: {_q(dev.name)}",
        f"  prefix: {_q(dev.prefix)}",
        f"  i2c_address: 0x{dev.i2c_address:02X}        # 7-bit",
        f"  reg_width: {dev.reg_width}",
        f"  addr_width: {dev.addr_width}",
        f"  byte_order: {dev.byte_order}",
        f"  auto_increment: {'true' if dev.auto_increment else 'false'}",
    ]
    if dev.description:
        out.append(f"  description: {_q(dev.description)}")
    if dev.source:
        out.append(f"  source: {_q(dev.source)}")
    out += ["", "registers:"]

    for r in dev.registers:
        out.append(f"  - name: {_q(r.name)}")
        out.append(f"    address: 0x{r.address:0{ax}X}")
        if r.access != "rw":
            out.append(f"    access: {r.access}")
        if r.reset is not None:
            out.append(f"    reset: 0x{r.reset:0{hx}X}")
        if r.description:
            out.append(f"    description: {_q(r.description)}")
        if r.fields:
            out.append("    fields:")
            for f in sorted(r.fields, key=lambda f: (-f.msb, f.overlay)):
                bits = str(f.msb) if f.msb == f.lsb else f'"{f.msb}:{f.lsb}"'
                parts = [f"name: {_q('-' if f.reserved else f.name)}", f"bits: {bits}"]
                if f.access:
                    parts.append(f"access: {f.access}")
                if f.overlay:
                    parts.append("overlay: true")
                if f.description:
                    parts.append(f"description: {_q(f.description)}")
                if f.enum:
                    parts.append("enum: {" + ", ".join(f"{_q(k)}: {v}" for k, v in f.enum.items()) + "}")
                out.append("      - {" + ", ".join(parts) + "}")
        out.append("")
    return "\n".join(out)
