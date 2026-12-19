"""Registry of importers and planned integrations."""

from __future__ import annotations

from .base import Importer, PlannedIntegration
from .epic import EpicImporter
from .files import EAImporter, SwitchImporter, UbisoftImporter
from .gog import GOGImporter
from .nintendo import NintendoImporter
from .psn import PSNImporter
from .retromanager import RetroManagerImporter
from .steam import SteamImporter
from .xbox import XboxImporter

IMPORTERS: dict[str, type[Importer]] = {
    cls.key: cls
    for cls in (
        SteamImporter,
        EpicImporter,
        GOGImporter,
        UbisoftImporter,
        EAImporter,
        PSNImporter,
        XboxImporter,
        NintendoImporter,
        SwitchImporter,
        RetroManagerImporter,
    )
}

# Shown in the library filters and in Settings but not built yet. None at the moment.
PLANNED: dict[str, PlannedIntegration] = {}

SOURCE_ORDER = ["steam", "epic", "gog", "ubi", "ea", "psn", "xbox", "nintendo", "switch", "retro"]


def extra_defaults(key: str) -> dict[str, bool]:
    """An importer's own on/off choices with their defaults (none for most)."""
    cls = IMPORTERS.get(key)
    return {o.name: o.default for o in cls.extra_options} if cls else {}


def source_info(key: str) -> dict[str, str]:
    if key in IMPORTERS:
        cls = IMPORTERS[key]
        return {"key": key, "label": cls.label, "group": cls.group, "short": cls.short, "color": cls.color}
    if key in PLANNED:
        p = PLANNED[key]
        return {"key": key, "label": p.label, "group": p.group, "short": p.short, "color": p.color}
    return {"key": key, "label": key.title(), "group": "pc", "short": key.upper()[:5], "color": "#C9CEDA"}


__all__ = ["IMPORTERS", "PLANNED", "SOURCE_ORDER", "extra_defaults", "source_info", "Importer"]
