"""Registry of importers and planned integrations."""

from __future__ import annotations

from .base import Importer, PlannedIntegration
from .retromanager import RetroManagerImporter
from .steam import SteamImporter

IMPORTERS: dict[str, type[Importer]] = {cls.key: cls for cls in (SteamImporter, RetroManagerImporter)}

# Shown in the library filters and in Settings so the whole picture is visible.
# Manual entries work for every source today; automatic import comes later.
PLANNED: dict[str, PlannedIntegration] = {
    p.key: p
    for p in (
        PlannedIntegration(
            "epic",
            "Epic Games",
            "pc",
            "EPIC",
            "#D0D4DC",
            "Planned: legendary CLI on the server, using its saved login.",
        ),
        PlannedIntegration(
            "gog",
            "GOG",
            "pc",
            "GOG",
            "#B57EDC",
            "Planned: GOG library API with a token stored on the server.",
        ),
        PlannedIntegration(
            "ubi", "Ubisoft Connect", "pc", "UBI", "#5AA7FF", "Planned: CSV import (no public API)."
        ),
        PlannedIntegration("ea", "EA app", "pc", "EA", "#FF7A66", "Planned: CSV import (no public API)."),
        PlannedIntegration(
            "psn",
            "PlayStation",
            "console",
            "PS",
            "#5C86E8",
            "Planned: PSN API with an access token from the server env file.",
        ),
        PlannedIntegration(
            "xbox",
            "Xbox",
            "console",
            "XBOX",
            "#6CC04A",
            "Planned: Xbox API with a key from the server env file.",
        ),
        PlannedIntegration(
            "switch",
            "Nintendo Switch",
            "console",
            "NSW",
            "#E8505B",
            "Manual entries. Nintendo has no API to import from.",
            phase="Manual only",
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
