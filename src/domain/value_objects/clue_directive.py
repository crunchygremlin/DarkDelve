"""Clue Directive value object for subtle in-world clues."""

from dataclasses import dataclass


@dataclass
class ClueDirective:
    """Compact clue specification for display-only in-world objects.
    
    NO player stat/flag mutation (cheat-proof).
    """
    kind: str          # "note" | "mural" | "bark"
    text: str          # <= 80 chars, compact, NO speeches/walls-of-text
    depth: int = 0
    target_mob: str = ""   # for "bark": which mob type barks it

    def __post_init__(self):
        """ENFORCE no walls of text / no cheat payloads."""
        if self.kind not in ("note", "mural", "bark"):
            self.kind = "note"
        if len(self.text) > 80:
            self.text = self.text[:77] + "..."