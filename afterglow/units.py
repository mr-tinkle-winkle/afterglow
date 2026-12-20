"""
File sizes as text, everywhere in afterglow (cards, Stats, Clear Edit Backups,
YouTube templates...). Settings > General > Appearance "Ibibytes" (on by default,
`appearance.binary_units`): KiB / MiB / GiB (powers of 1024); off: KB / MB / GB
(powers of 1000, what drive makers and most file managers' "decimal" mode use).
"""
from __future__ import annotations


def binary_units() -> bool:
    try:
        from . import config
        return bool(getattr(config.load_readonly().appearance, "binary_units", True))
    except Exception:  # noqa: BLE001
        return True


def format_size(n, binary: "bool | None" = None) -> str:
    """'512 B', '3.4 MiB' / '3.6 MB', '1.2 GiB'..."""
    if binary is None:
        binary = binary_units()
    base = 1024.0 if binary else 1000.0
    units = ("B", "KiB", "MiB", "GiB", "TiB") if binary else ("B", "KB", "MB", "GB", "TB")
    value = float(n)
    for unit in units:
        if abs(value) < base or unit == units[-1]:
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= base
    return f"{value:.1f} {units[-1]}"
