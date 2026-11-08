"""Load and expose the game YAML configuration."""

import yaml

from src.infrastructure.configuration.paths import CONFIG_PATH

def load_config() -> dict:
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f)

CONFIG = load_config()
