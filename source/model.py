"""Register-map data model and validation.

The model is deliberately small: a Device holds Registers, a Register holds
Fields. Everything is validated once, in Device.validate(), so the generators
can assume a consistent map.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

# Register-level access types.
#   rw : read/write
#   ro : read only (writes rejected by the driver)
#   wo : write only (reads and read-modify-write rejected by the driver)
REG_ACCESS = {"rw", "ro", "wo"}

# Field-level access types. Default: inherit from register.
#   w0c : flag cleared by writing 0, writing 1 has no effect
#   w1c : flag cleared by writing 1, writing 0 has no effect
#   rc  : cleared on read
FIELD_ACCESS = {"rw", "ro", "wo", "w0c", "w1c", "rc"}

_IDENT_RE = re.compile(r"[^A-Za-z0-9]+")


class RegMapError(ValueError):
    """Raised for any inconsistency in the register description."""


def c_ident(name: str) -> str:
    """Turn a datasheet name into an upper-case C identifier fragment.

    'Control_1' -> 'CONTROL_1', '12_24' -> '12_24', 'AE_Y/MO' -> 'AE_Y_MO'.
    The result may start with a digit; it is always used behind a prefix.
    """
    s = _IDENT_RE.sub("_", name.strip()).strip("_").upper()
    if not s:
        raise RegMapError(f"name {name!r} has no usable characters")
    return s


def parse_bits(spec) -> tuple[int, int]:
    """Parse a bit spec into (msb, lsb).

    Accepts 5, "5", "7:4", "4:7", "[7:4]", "7..4".
    """
    if isinstance(spec, bool):
        raise RegMapError(f"invalid bit spec {spec!r}")
    if isinstance(spec, int):
        return spec, spec
    s = str(spec).strip().strip("[]").replace("..", ":").replace("-", ":")
    parts = [p.strip() for p in s.split(":")]
    try:
        if len(parts) == 1:
            b = int(parts[0], 0)
            return b, b
        if len(parts) == 2:
            a, b = int(parts[0], 0), int(parts[1], 0)
            return max(a, b), min(a, b)
    except ValueError:
        pass
    raise RegMapError(f"invalid bit spec {spec!r}")


def parse_int(value, what: str) -> int:
    """Parse ints written as 12, '0x0C', '0Ch', '0b1100', '0000 1100'."""
    if isinstance(value, bool):
        raise RegMapError(f"{what}: invalid number {value!r}")
    if isinstance(value, int):
        return value
    s = str(value).strip().replace("_", "")
    try:
        if re.fullmatch(r"[0-9A-Fa-f]+[hH]", s):
            return int(s[:-1], 16)
        if re.fullmatch(r"[01]{4}( [01]{4})+", s):  # datasheet binary '0000 1000'
            return int(s.replace(" ", ""), 2)
        return int(s, 0)
    except ValueError:
        raise RegMapError(f"{what}: invalid number {value!r}") from None


@dataclass
class Field:
    name: str
    msb: int
    lsb: int
    access: Optional[str] = None  # None = inherit register access
    reserved: bool = False
    description: str = ""
    enum: dict = field(default_factory=dict)  # value name -> int
    overlay: bool = False  # alternate view of bits already used by another field (e.g. 24 h mode)

    @property
    def ident(self) -> str:
        return c_ident(self.name)

    @property
    def width(self) -> int:
        return self.msb - self.lsb + 1

    @property
    def mask(self) -> int:
        return ((1 << self.width) - 1) << self.lsb

    @property
    def bits_str(self) -> str:
        return str(self.lsb) if self.msb == self.lsb else f"{self.msb}:{self.lsb}"


@dataclass
class Register:
    name: str
    address: int
    access: str = "rw"
    reset: Optional[int] = None
    description: str = ""
    fields: List[Field] = field(default_factory=list)

    @property
    def ident(self) -> str:
        return c_ident(self.name)

    @property
    def readable(self) -> bool:
        return self.access in ("rw", "ro")

    @property
    def writable(self) -> bool:
        return self.access in ("rw", "wo")

    @property
    def defined_fields(self) -> List[Field]:
        return [f for f in self.fields if not f.reserved]

    @property
    def reserved_mask(self) -> int:
        return sum(f.mask for f in self.fields if f.reserved)

    def field_access(self, f: Field) -> str:
        return f.access or self.access

    def access_mask(self, *kinds: str) -> int:
        return sum(f.mask for f in self.defined_fields if self.field_access(f) in kinds)


@dataclass
class Device:
    name: str
    prefix: str
    i2c_address: int
    reg_width: int = 8  # data bits per register: 8, 16 or 32
    addr_width: int = 8  # register-address bits sent on the bus: 8 or 16
    byte_order: str = "big"  # order of multi-byte addresses/values on the bus
    auto_increment: bool = True
    description: str = ""
    source: str = ""
    registers: List[Register] = field(default_factory=list)

    @property
    def ident(self) -> str:
        return c_ident(self.prefix)

    @property
    def reg_bytes(self) -> int:
        return self.reg_width // 8

    @property
    def addr_bytes(self) -> int:
        return self.addr_width // 8

    @property
    def c_type(self) -> str:
        return f"uint{self.reg_width}_t"

    @property
    def addr_c_type(self) -> str:
        return f"uint{self.addr_width}_t"

    @property
    def hex_digits(self) -> int:
        return self.reg_width // 4

    @property
    def addr_hex_digits(self) -> int:
        return self.addr_width // 4

    def validate(self) -> List[str]:
        """Check the whole map. Raises RegMapError, returns a list of warnings."""
        warnings: List[str] = []
        errors: List[str] = []

        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.prefix or ""):
            errors.append(f"prefix {self.prefix!r} is not a valid C identifier")
        if not 0x08 <= self.i2c_address <= 0x77:
            errors.append(
                f"i2c_address 0x{self.i2c_address:02X} is outside the 7-bit "
                "non-reserved range 0x08..0x77 (give the 7-bit address, not the 8-bit write byte)"
            )
        if self.reg_width not in (8, 16, 32):
            errors.append(f"reg_width must be 8, 16 or 32, got {self.reg_width}")
        if self.addr_width not in (8, 16):
            errors.append(f"addr_width must be 8 or 16, got {self.addr_width}")
        if self.byte_order not in ("big", "little"):
            errors.append(f"byte_order must be 'big' or 'little', got {self.byte_order!r}")
        if not self.registers:
            errors.append("no registers defined")
        if errors:
            raise RegMapError("\n".join(errors))

        max_addr = (1 << self.addr_width) - 1
        seen_addr: dict[int, str] = {}
        seen_ident: dict[str, str] = {}

        for reg in self.registers:
            where = f"register {reg.name!r}"
            if reg.access not in REG_ACCESS:
                errors.append(f"{where}: access {reg.access!r} not in {sorted(REG_ACCESS)}")
            if not 0 <= reg.address <= max_addr:
                errors.append(f"{where}: address 0x{reg.address:X} out of range")
            if reg.address in seen_addr:
                errors.append(
                    f"{where}: address 0x{reg.address:02X} already used by {seen_addr[reg.address]!r}"
                )
            seen_addr[reg.address] = reg.name
            if reg.ident in seen_ident:
                errors.append(f"{where}: C name {reg.ident} collides with {seen_ident[reg.ident]!r}")
            seen_ident[reg.ident] = reg.name
            if reg.reset is not None and not 0 <= reg.reset < (1 << self.reg_width):
                errors.append(f"{where}: reset value 0x{reg.reset:X} does not fit {self.reg_width} bits")

            used = 0
            field_idents: dict[str, str] = {}
            for f in reg.fields:
                fwhere = f"{where}, field {f.name!r}"
                if f.lsb < 0 or f.msb >= self.reg_width:
                    errors.append(f"{fwhere}: bits {f.bits_str} outside a {self.reg_width}-bit register")
                    continue
                if f.access is not None and f.access not in FIELD_ACCESS:
                    errors.append(f"{fwhere}: access {f.access!r} not in {sorted(FIELD_ACCESS)}")
                if f.overlay:
                    if f.reserved:
                        errors.append(f"{fwhere}: an overlay field cannot be reserved")
                elif used & f.mask:
                    errors.append(f"{fwhere}: bits {f.bits_str} overlap another field "
                                  "(set overlay: true if this is an alternate layout)")
                else:
                    used |= f.mask
                if not f.reserved:
                    if f.ident in field_idents:
                        errors.append(f"{fwhere}: C name {f.ident} used twice in this register")
                    field_idents[f.ident] = f.name
                    for ename, evalue in f.enum.items():
                        if not 0 <= evalue < (1 << f.width):
                            errors.append(f"{fwhere}: enum {ename}={evalue} does not fit {f.width} bits")
                # A field write from a read-only register is meaningless.
                if reg.access == "ro" and f.access in ("wo", "w0c", "w1c"):
                    errors.append(f"{fwhere}: writable field in read-only register")

            full = (1 << self.reg_width) - 1
            if reg.fields and used != full:
                missing = full & ~used
                warnings.append(
                    f"{where}: bits not covered by any field (mask 0x{missing:0{self.hex_digits}X}); "
                    "mark them reserved if that is intended"
                )
            if not reg.readable and reg.fields and any(
                reg.field_access(f) in ("w0c", "w1c", "rc") for f in reg.fields
            ):
                warnings.append(f"{where}: write-only register has flag fields")

        if errors:
            raise RegMapError("\n".join(errors))

        self.registers.sort(key=lambda r: r.address)
        if not self.auto_increment:
            warnings.append("auto_increment is false: burst functions will be generated as register loops")
        return warnings
