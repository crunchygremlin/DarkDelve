 #!/usr/bin/env python3
"""
DarkDelve - A Traditional Roguelike with Local LLM Content Generation
Entry point and compatibility facade for the extracted runtime modules.
"""

import sys
import os
import json
import random
import re
import time
import uuid
import subprocess
import threading
import queue
import platform
import urllib.request
import traceback
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple, Any, Set
from enum import Enum
from pathlib import Path

import tcod
import numpy as np
import yaml
import requests

# Import renderer classes
from src.presentation.renderer import create_renderer

# Import combat damage log
from src.infrastructure.persistence.combat_damage_log import CombatDamageLog

# Import Fuzion combat system
from src.domain.value_objects.combat_config import COMBAT_CONFIG
from src.domain.value_objects.core_types import (
    CombatEvent, CombatLog, EquipmentSlot, HitResult, ItemType, MobTier, SkillType,
)
from src.domain.entities.core_entities import (
    Entity, Inventory, Item, LevelTheme, MobRoster, MobTemplate,
)
from src.domain.services.combat_resolver import CombatResolver
from src.domain.services.energy_system import EnergySystem
from src.domain.services.fov_system import FOVSystem
from src.domain.services.navigation import find_path, heuristic, tunnel_between
from src.shared.utils.dice import parse_dice
from src.domain.value_objects.damage_caps import clamp_monster_damage, clamp_player_damage

# Import emoji lookup tables
from src.presentation.item_emoji import get_item_emoji
from src.presentation.monster_emoji import get_monster_emoji

# Import entity story components
from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
from src.domain.value_objects.clue_directive import ClueDirective
from src.domain.value_objects.entity_memory import EntityMemory
from src.application.services.endgame_service import EndgameService
from src.domain.services.entity_story_telemetry import EntityStoryTelemetry

# Import agent system
from src.domain.agents import (
    Agent, AgentType, AgentManager, LLMAgent, LLMAgentConfig, RandomAgent, CommanderAgent
)
from src.domain.agents.integration import AgentTurnProcessor, AgentTurnContext
from src.domain.agents.state import AgentGameState, EntityState, ItemState

# Import DM LLM integration
from src.domain.value_objects.llm_logging import LLMLogger, LLMCallLog
from src.domain.value_objects.llm_observability import recent_ui_entries
from src.domain.value_objects.perception import PerceptionStatus
from src.domain.services.behavior_script_service import BehaviorScriptService
from src.domain.agents.dungeon_master_agent import DungeonMasterAgent
from src.domain.services.level_design_service import LevelDesignService
from src.application.services.content_generator import (
    ContentGenerator, _coerce_int, _normalize_special_effect,
    _detect_effect_keyword, _extract_effect_strength,
    create_depth_default_roster, create_default_roster, create_default_items,
)
from src.application.services.dungeon_generator import DungeonGenerator
from src.infrastructure.content_cache import ContentCache
from src.infrastructure.external.ollama_service import OllamaService
from src.application.services.llm_worker import llm_worker_func
from src.domain.value_objects.depth_scaling import (
    depth_power_band, depth_defense_band, tier_counts_for_depth,
    monster_theme_for_depth, elemental_undead_bias, clamp,
)
from src.domain.services.level_layout_planner import plan_goblin_home_layout, GoblinHomePlacement

# Phase F facade: runtime classes live in src/, but existing imports and patch
# points continue to resolve through this module.
from src.application.game_session.game import Game
from src.application.game_session.game_state import GameState
from src.application.game_session.systems import IdentificationSystem, SurvivalSystem
from src.application.services.commander_llm import (
    enqueue_commander_prompt, get_llm_metrics, interpret_commander_action,
    llm_metrics, llm_request_queue, llm_response_queue, local_llm_worker,
    process_llm_responses, validate_llm_response,
)
from src.infrastructure.configuration.game_config import CONFIG, load_config
from src.infrastructure.configuration.paths import (
    ASSETS_PATH, CACHE_PATH, CONFIG_PATH, HIGHSCORES_PATH, SAVES_PATH, VENDOR_PATH,
)
from src.infrastructure.external.embedded_ollama import EmbeddedOllama
from src.infrastructure.persistence.game_save import SaveSystem
from src.infrastructure.persistence.run_highscores import HighScores
from src.presentation.input_handler import InputHandler
from src.presentation.theme import COLORS, ROGUELIKE_SYMBOLS, get_symbol
from src.presentation.ui import UI

# =============================================================================
# UTILITIES
# =============================================================================

def clamp(value: int, min_val: int, max_val: int) -> int:
    return max(min_val, min(value, max_val))


# =============================================================================
# SYMBOLS & COLORS
# =============================================================================




# =============================================================================
# ENUMS & DATA CLASSES
# =============================================================================

# =============================================================================
# IDENTIFICATION SYSTEM
# =============================================================================


# =============================================================================
# SURVIVAL SYSTEM (HUNGER)
# =============================================================================


# =============================================================================
# GAME STATE
# =============================================================================


# =============================================================================
# HIGH SCORES
# =============================================================================


# =============================================================================
# SAVE/LOAD
# =============================================================================


# =============================================================================
# AI SYSTEMS
# =============================================================================



# =============================================================================
# LLM INTEGRATION
# =============================================================================






# =============================================================================
# UI RENDERING
# =============================================================================


# =============================================================================
# INPUT HANDLING
# =============================================================================


# =============================================================================
# MAIN GAME CLASS
# =============================================================================


# =============================================================================
# INSTRUCTION PROMPT HELPER
# =============================================================================

INSTRUCTION_PATH = Path(__file__).parent / "playtest" / "instructions.json"


def load_instruction_prompt(target: str) -> str:
    """Load and format playtest instructions for the specified target."""
    from playtest.instruction_bus import InstructionBus

    bus = InstructionBus(path=INSTRUCTION_PATH)
    return bus.get_prompt_text(target)


# =============================================================================
# ENTRY POINT
# =============================================================================

def main():
    import argparse
    parser = argparse.ArgumentParser(description="DarkDelve - A Traditional Roguelike")
    parser.add_argument("--playtest", action="store_true", help="Run in AI playtest mode")
    parser.add_argument("--turns", type=int, default=500, help="Max turns for playtest mode")
    parser.add_argument(
        "--verbose", "--debug", dest="verbose", action="store_true",
        help="Show debug log lines (out-of-range attack tries, etc.)",
    )
    args = parser.parse_args()

    # Verbose filter for debug logs (mosan: p_mxwe83yx_d93bf4).
    if args.verbose:
        CONFIG.setdefault("gameplay", {})["verbose"] = True

    # Set random seed if provided
    if CONFIG['game']['seed'] is not None:
        random.seed(CONFIG['game']['seed'])
        np.random.seed(CONFIG['game']['seed'])

    playtest_config = CONFIG.get('playtest', {})
    playtest_enabled = args.playtest or playtest_config.get('enabled', False)
    
    if playtest_enabled:
        from src.infrastructure.services.mcp_integration import MCPPlaytester
        from ollama_playtester import PlaytestConfig
        game = Game()
        game.initialize()
        config = PlaytestConfig(max_turns=args.turns)
        playtester = MCPPlaytester(
            game=game,
            config=config,
            config_path=playtest_config.get('config_path'),
            auto_initialize=False,
        )
        result = playtester.run()
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        return 0 if result.status in {'exit', 'max_turns'} else 1

    game = Game()
    game.run()

if __name__ == "__main__":
    main()
