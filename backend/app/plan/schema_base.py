"""Validators shared by the plan and its elements (their own module so neither imports the other)."""
from __future__ import annotations


def hex_color(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip()
    if not (len(v) == 7 and v.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in v[1:])):
        raise ValueError("colours must be #RRGGBB")
    return v.upper()
