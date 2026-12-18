"""Registry of importers and planned integrations."""

from __future__ import annotations

from .base import Importer, PlannedIntegration
from .epic import EpicImporter
from .files import EAImporter, SwitchImporter, UbisoftImporter
from .gog import GOGImporter
from .retromanager import RetroManagerImporter
from .steam import SteamImporter

IMPORTERS: dict[str, type[Importer]] = {
    cls.key: cls
    for cls in (
        SteamImporter,
        EpicImporter,
        GOGImporter,
        UbisoftImporter,
        EAImporter,
        SwitchImporter,
        RetroManagerImporter,
    )
}

# Shown in the library filters and in Settings so the whole picture is visible.
# Manual entries work for these today; automatic import is planned for phase 3
# (see docs/phase3-console-importers.md).
PLANNED: dict[str, PlannedIntegration] = {
    p.key: p
    for p in (
        PlannedIntegration(
            "psn",
            "PlayStation",
            "console",
            "PS",
            "#5C86E8",
            "Planned for phase 3: purchased games from PlayStation Network (not PS Plus), "
            "with a one-time sign-in from Settings.",
            phase="Phase 3",
        ),
        PlannedIntegration(
            "xbox",
            "Xbox",
            "console",
            "XBOX",
            "#6CC04A",
            "Planned for phase 3: Xbox games you bought (not Game Pass), with a one-time "
            "Microsoft sign-in from Settings.",
            phase="Phase 3",
        ),
    )
}

SOURCE_ORDER = ["steam", "epic", "gog", "ubi", "ea", "psn", "xbox", "switch", "retro"]


def source_info(key: str) -> dict[str, str]:
    if key in IMPORTERS:
        cls = IMPORTERS[key]
        return {"key": key, "label": cls.label, "group": cls.group, "short": cls.short, "color": cls.color}
    if key in PLANNED:
        p = PLANNED[key]
        return {"key": key, "label": p.label, "group": p.group, "short": p.short, "color": p.color}
    return {"key": key, "label": key.title(), "group": "pc", "short": key.upper()[:5], "color": "#C9CEDA"}


__all__ = ["IMPORTERS", "PLANNED", "SOURCE_ORDER", "source_info", "Importer"]
