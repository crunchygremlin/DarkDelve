"""Filesystem locations used by the runtime game."""

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = PROJECT_ROOT / "config" / "game.yaml"
ASSETS_PATH = PROJECT_ROOT / "assets"
VENDOR_PATH = PROJECT_ROOT / "vendor"
CACHE_PATH = PROJECT_ROOT / "cache"
SAVES_PATH = PROJECT_ROOT / "saves"
HIGHSCORES_PATH = PROJECT_ROOT / "highscores.json"
