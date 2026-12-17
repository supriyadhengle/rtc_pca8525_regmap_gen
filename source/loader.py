"""Load a register map from YAML or CSV into the model."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import yaml

from model import Device, Field, RegMapError, Register, parse_bits, parse_int

RESERVED_NAMES = {"", "-", "R", "T", "RES", "RESERVED", "RSVD"}

DEVICE_KEYS = {
    "name", "prefix", "i2c_address", "reg_width", "addr_width",
    "byte_order", "auto_increment", "description", "source",
}


def _bool(v) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "y", "x")


def _check_name(raw, where: str) -> None:
    # YAML turns 12_24 into the integer 1224 and 0x10 into 16: insist on quotes.
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        raise RegMapError(f"{where}: name {raw!r} was read as a number; put it in quotes in the YAML")


def _field_from_dict(d: Dict[str, Any], reg_name: str) -> Field:
    _check_name(d.get("name", ""), f"register {reg_name!r} field")
    if "bits" not in d:
        raise RegMapError(f"register {reg_name!r}: field {d.get('name')!r} has no 'bits'")
    name = str(d.get("name", "")).strip()
    msb, lsb = parse_bits(d["bits"])
    reserved = _bool(d.get("reserved", False)) or name.upper() in RESERVED_NAMES
    if reserved and name.upper() in RESERVED_NAMES:
        name = f"RSVD_{msb}" if msb == lsb else f"RSVD_{msb}_{lsb}"
    enum = {str(k): parse_int(v, f"{reg_name}.{name} enum {k}") for k, v in (d.get("enum") or {}).items()}
    access = d.get("access")
    return Field(
        name=name,
        msb=msb,
        lsb=lsb,
        access=str(access).strip().lower() if access else None,
        reserved=reserved,
        description=str(d.get("description", "") or "").strip(),
        enum=enum,
        overlay=_bool(d.get("overlay", False)),
    )


def _register_from_dict(d: Dict[str, Any]) -> Register:
    if "name" not in d or "address" not in d:
        raise RegMapError(f"register entry needs 'name' and 'address': {d!r}")
    _check_name(d["name"], "register")
    name = str(d["name"]).strip()
    reset = d.get("reset")
    return Register(
        name=name,
        address=parse_int(d["address"], f"{name}.address"),
        access=str(d.get("access", "rw")).strip().lower(),
        reset=None if reset in (None, "", "-") else parse_int(reset, f"{name}.reset"),
        description=str(d.get("description", "") or "").strip(),
        fields=[_field_from_dict(f, name) for f in (d.get("fields") or [])],
    )


def _device_from_dict(d: Dict[str, Any], registers: List[Register]) -> Device:
    unknown = set(d) - DEVICE_KEYS
    if unknown:
        raise RegMapError(f"unknown device keys: {sorted(unknown)}")
    if "prefix" not in d and "name" not in d:
        raise RegMapError("device needs at least 'name' or 'prefix'")
    if "i2c_address" not in d:
        raise RegMapError("device needs 'i2c_address' (7-bit)")
    name = str(d.get("name") or d["prefix"])
    return Device(
        name=name,
        prefix=str(d.get("prefix") or name),
        i2c_address=parse_int(d["i2c_address"], "i2c_address"),
        reg_width=int(d.get("reg_width", 8)),
        addr_width=int(d.get("addr_width", 8)),
        byte_order=str(d.get("byte_order", "big")).lower(),
        auto_increment=_bool(d.get("auto_increment", True)),
        description=str(d.get("description", "") or "").strip(),
        source=str(d.get("source", "") or "").strip(),
        registers=registers,
    )


def registers_from_csv(path: Path) -> List[Register]:
    """Read a CSV with one row per field (or per register without fields).

    Columns (header names, case-insensitive):
      register, address, access, reset, register_description,
      field, bits, field_access, reserved, description
    Register columns only need to be filled on the first row of each register.
    """
    regs: Dict[str, Register] = {}
    order: List[str] = []
    current: Optional[Register] = None
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise RegMapError(f"{path}: empty CSV")
        reader.fieldnames = [h.strip().lower() for h in reader.fieldnames]
        for lineno, row in enumerate(reader, start=2):
            row = {k: (v or "").strip() for k, v in row.items() if k}
            if not any(row.values()) or row.get("register", "").startswith("#"):
                continue
            reg_name = row.get("register", "")
            if reg_name:
                if reg_name not in regs:
                    if not row.get("address"):
                        raise RegMapError(f"{path}:{lineno}: register {reg_name!r} needs an address")
                    regs[reg_name] = _register_from_dict({
                        "name": reg_name,
                        "address": row["address"],
                        "access": row.get("access") or "rw",
                        "reset": row.get("reset") or None,
                        "description": row.get("register_description", ""),
                    })
                    order.append(reg_name)
                current = regs[reg_name]
            if current is None:
                raise RegMapError(f"{path}:{lineno}: field row before any register")
            if row.get("bits"):
                current.fields.append(_field_from_dict({
                    "name": row.get("field", ""),
                    "bits": row["bits"],
                    "access": row.get("field_access") or None,
                    "reserved": row.get("reserved") or False,
                    "description": row.get("description", ""),
                }, current.name))
    return [regs[n] for n in order]


def load(path: str | Path, device_overrides: Optional[Dict[str, Any]] = None) -> Device:
    """Load a .yaml/.yml file (optionally pointing at a CSV) or a bare .csv file."""
    path = Path(path)
    overrides = {k: v for k, v in (device_overrides or {}).items() if v is not None}
    suffix = path.suffix.lower()

    if suffix in (".yaml", ".yml"):
        with open(path, encoding="utf-8") as fh:
            doc = yaml.safe_load(fh) or {}
        if not isinstance(doc, dict):
            raise RegMapError(f"{path}: top level must be a mapping")
        dev = dict(doc.get("device") or {})
        dev.update(overrides)
        if "registers_csv" in doc:
            registers = registers_from_csv(path.parent / doc["registers_csv"])
        else:
            registers = [_register_from_dict(r) for r in _as_list(doc.get("registers"))]
        return _device_from_dict(dev, registers)

    if suffix == ".csv":
        return _device_from_dict(overrides, registers_from_csv(path))

    raise RegMapError(f"{path}: unsupported input type {suffix!r} (use .yaml, .yml or .csv)")


def _as_list(v) -> Iterable[Dict[str, Any]]:
    if v is None:
        return []
    if not isinstance(v, list):
        raise RegMapError("'registers' must be a list")
    return v
