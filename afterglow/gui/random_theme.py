"""
Random Theme on Launch (Settings > General > Theme): each time afterglow starts,
one of the chosen themes is picked at random and saved as the theme, before
anything is drawn. Never the same theme twice in a row when there's a choice.
"""
from __future__ import annotations

import random

from .. import config as config_module


def all_ids() -> list[str]:
    from . import theme_presets
    return list(theme_presets.ORDER)


def pool(appearance) -> list[str]:
    """The themes it picks from (unknown ids dropped; nothing chosen = every theme)."""
    known = all_ids()
    chosen = [t.strip() for t in (getattr(appearance, "random_theme_pool", "") or "").split(",") if t.strip()]
    chosen = [t for t in chosen if t in known]
    return chosen or known


def pick_on_launch(rng: "random.Random | None" = None) -> "str | None":
    """Switch to a random theme if the option is on; returns the theme picked."""
    try:
        settings = config_module.load()
    except Exception:  # noqa: BLE001
        return None
    a = settings.appearance
    if not getattr(a, "random_theme", False):
        return None
    choices = pool(a)
    if len(choices) > 1:
        choices = [t for t in choices if t != a.theme]
    theme = (rng or random).choice(choices)
    if theme != a.theme:
        a.theme = theme
        config_module.save(settings)
    return theme
