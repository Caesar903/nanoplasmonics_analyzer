"""Declarative description of editable settings.

The GUI builds its forms from these specifications, so labels, ranges and
help texts live next to the data they describe and can be checked in tests.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Sequence


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str                         # float | optfloat | int | bool | text | choice | color
    default: Any = None
    choices: Sequence[tuple[Any, str]] = ()   # (value, German label)
    minimum: float = -1e12
    maximum: float = 1e12
    step: float = 1.0
    decimals: int = 3
    suffix: str = ""
    help: str = ""
    section: str = ""
    advanced: bool = False
    placeholder: str = ""             # shown for empty optional values ("automatisch")


def defaults(fields: Sequence[Field]) -> dict[str, Any]:
    return {f.key: f.default for f in fields}


def by_section(fields: Sequence[Field]) -> dict[str, list[Field]]:
    out: dict[str, list[Field]] = {}
    for f in fields:
        out.setdefault(f.section, []).append(f)
    return out


def coerce(field: Field, value: Any) -> Any:
    """Convert a stored/loaded value to the field's type; fall back to default."""
    try:
        if field.kind == "float":
            return float(value)
        if field.kind == "optfloat":
            return None if value in (None, "") else float(value)
        if field.kind == "int":
            return int(value)
        if field.kind == "bool":
            return bool(value)
        if field.kind == "choice":
            allowed = [c[0] for c in field.choices]
            return value if value in allowed else field.default
        return "" if value is None else str(value)
    except (TypeError, ValueError):
        return field.default


def find(fields: Sequence[Field], key: str) -> Optional[Field]:
    return next((f for f in fields if f.key == key), None)
