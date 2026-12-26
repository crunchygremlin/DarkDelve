"""Tone dials that steer the LLM's level design toward a chosen feel.

They are intent, not engine numbers: the player or designer sets them in
config, and they only reach prompts. Each dial is an integer -2..+2 with 0 as
the current default, so an unset config behaves exactly as before.

- alignment: -2 evil, 0 neutral, +2 good
- grit:      -2 clean, 0 neutral, +2 gritty
- genre:     free text, e.g. "grimdark fantasy", "cosmic horror"

The clamps are mirrored as rule nodes (mosan: p_my3klxpz_55e448) and the dials
as knob nodes (mosan: p_my3klxq8_37e158) in the graph.
"""

from typing import Any, Dict, Mapping

__all__ = [
    "DIAL_MIN",
    "DIAL_MAX",
    "GENRE_MAX_CHARS",
    "theme_dials",
    "format_theme_dials",
    "theme_tone_block",
]

DIAL_MIN = -2
DIAL_MAX = 2
GENRE_MAX_CHARS = 60

_WORDING = {
    "alignment": {2: "good (kind, orderly, hopeful people)", 1: "mostly good",
                  -1: "mostly evil", -2: "evil (cruel, corrupt, no mercy)"},
    "grit": {2: "gritty (filth, rot, blood, hard living)", 1: "grim",
             -1: "tidy", -2: "clean (swept stone, healthy air, no gore)"},
}


def _dial(raw: Any, default: int = 0) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(DIAL_MIN, min(DIAL_MAX, value))


def theme_dials(config: Mapping[str, Any]) -> Dict[str, Any]:
    """Read and clamp the tone dials from config."""
    section = (config or {}).get("dungeon_master", {}) or {}
    dials = section.get("theme_dials", {}) or {}
    genre = str(dials.get("genre", "") or "").strip()[:GENRE_MAX_CHARS]
    return {
        "alignment": _dial(dials.get("alignment", 0)),
        "grit": _dial(dials.get("grit", 0)),
        "genre": genre,
    }


def format_theme_dials(config: Mapping[str, Any]) -> str:
    """One prompt line that states the tone dials in plain words."""
    dials = theme_dials(config)
    parts = []
    for key in ("alignment", "grit"):
        value = dials[key]
        if value:
            parts.append(f"{key} {value:+d} = {_WORDING[key][value]}")
    if dials["genre"]:
        parts.append(f"genre = {dials['genre']}")
    if not parts:
        return ""
    return "TONE DIALS (fixed by the player, obey them): " + "; ".join(parts)


def theme_tone_block(theme: str = "", mood: str = "", dials_line: str = "") -> str:
    """Shared theme/mood/tone block used by the level-theme, floor-plan and map
    prompts, so all three carry the same tone line for one config
    (mosan: p_my15bf3r_6ca48d)."""
    parts = []
    if theme or mood:
        parts.append(f"THEME: {theme or '(unset)'}")
        parts.append(f"MOOD: {mood or '(unset)'}")
    if dials_line:
        parts.append(dials_line)
    return " | ".join(parts)
