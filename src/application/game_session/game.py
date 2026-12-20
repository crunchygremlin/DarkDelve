"""Application-layer orchestration for a DarkDelve run."""

import queue
import random
import sys
import threading
import time
import traceback
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np
import tcod

from src.application.game_session.game_state import GameState
from src.application.game_session.systems import IdentificationSystem, SurvivalSystem
from src.application.services.commander_llm import (
    interpret_commander_action, llm_request_queue, llm_response_queue,
    local_llm_worker, process_llm_responses,
)
from src.application.services.content_generator import ContentGenerator, create_default_items
from src.application.services.dungeon_generator import DungeonGenerator
from src.application.services.llm_worker import llm_worker_func
from src.domain.agents import AgentManager, AgentType, CommanderAgent, RandomAgent
from src.domain.agents.dungeon_master_agent import DungeonMasterAgent
from src.domain.agents.integration import AgentTurnProcessor
from src.domain.entities.core_entities import (
    Entity, Inventory, Item, LevelTheme, MobRoster, MobTemplate,
)
from src.domain.services.behavior_script_service import BehaviorScriptService
from src.domain.services.combat_resolver import CombatResolver
from src.domain.services.energy_system import EnergySystem
from src.domain.services.entity_story_telemetry import EntityStoryTelemetry
from src.domain.services.floor_plan_director import FloorPlanDirector
from src.domain.services.fov_system import FOVSystem
from src.domain.services.level_design_service import LevelDesignService
from src.domain.services.level_layout_planner import plan_goblin_home_layout
from src.domain.services.navigation import find_path
from src.domain.value_objects.clue_directive import ClueDirective
from src.domain.value_objects.core_types import (
    CombatEvent, CombatLog, EquipmentSlot, HitResult, ItemType, MobTier,
)
from src.domain.services.bark_channel import BarkChannel, line_clear
from src.domain.story.prison import PRISON
from src.domain.value_objects.bark import Bark, tongue_for_theme
from src.domain.value_objects.bark_codex import BarkCodex
from src.domain.value_objects.depth_scaling import monster_theme_for_depth
from src.domain.value_objects.entity_memory import EntityMemory
from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
from src.domain.value_objects.floor_plan import (
    FloorPlan, item_count_for_floor, scale_spawn_count,
)
from src.domain.value_objects.floor_record import FloorRecord
from src.domain.value_objects.guardian_ledger import GuardianLedger, should_place_stone
from src.domain.value_objects.llm_logging import LLMLogger
from src.domain.value_objects.llm_observability import recent_ui_entries
from src.domain.value_objects.perception import PerceptionStatus
from src.infrastructure.configuration.game_config import CONFIG
from src.infrastructure.configuration.paths import (
    ASSETS_PATH, CACHE_PATH, HIGHSCORES_PATH, SAVES_PATH,
)
from src.infrastructure.content_cache import ContentCache
from src.infrastructure.external.embedded_ollama import EmbeddedOllama
from src.infrastructure.external.ollama_service import OllamaService
from src.infrastructure.persistence.combat_damage_log import CombatDamageLog
from src.infrastructure.persistence.game_save import SaveSystem
from src.infrastructure.persistence.run_highscores import HighScores
from src.presentation.input_handler import InputHandler
from src.presentation.renderer import Renderer, create_renderer
from src.presentation.theme import COLORS
from src.presentation.ui import UI

class Game:
    def __init__(self):
        self.config = CONFIG
        self.running = True
        self.state = GameState()
        self.player: Optional[Entity] = None
        self.dungeon_map: Optional[np.ndarray] = None
        self.entities: List[Entity] = []
        self.energy_system = EnergySystem()
        self.fov_system = FOVSystem(radius=8)
        self.combat_log = CombatLog()
        self.combat_damage_log = CombatDamageLog()
        self.dungeon_generator = DungeonGenerator(self.config)
        self.content_generator = None
        self.ollama: Optional[EmbeddedOllama] = None
        self.cache: Optional[ContentCache] = None
        self.save_system = SaveSystem(SAVES_PATH)
        self.highscores = HighScores(HIGHSCORES_PATH)
        self.identification = IdentificationSystem()
        self.survival = SurvivalSystem(self.config)
        self.current_theme: Optional[LevelTheme] = None
        self.floor_plan: Optional[FloorPlan] = None
        self.stair_down_pos: Optional[Tuple[int, int]] = None
        self.stair_up_pos: Optional[Tuple[int, int]] = None
        self.fov: Optional[np.ndarray] = None
        self.explored: Optional[np.ndarray] = None
        self.turn = 0
        self.screen_width = self.config['display']['width']
        self.screen_height = self.config['display']['height']
        self.context: Optional[tcod.context.Context] = None
        self.renderer: Optional[Renderer] = None
        self.ui: Optional[UI] = None
        self.input_handler: Optional[InputHandler] = None
        self.llm_thread: Optional[threading.Thread] = None
        self.showing_inventory = False
        self.showing_character = False
        self.showing_menu = False
        self.menu_selection = 0
        self.message_log: List[str] = []
        self.combat_message_log: Dict[str, List[str]] = {
            "player_actions": [],
            "against_player": [],
            "observable": [],
        }
        
        # Agent system integration
        self.agent_manager = AgentManager()
        self.turn_processor: Optional[AgentTurnProcessor] = None
        
        # DM LLM integration
        self.dm_enabled = False
        self.llm_logger: Optional[LLMLogger] = None
        self.dm_agent: Optional[DungeonMasterAgent] = None
        self.llm_request_queue: Optional[queue.Queue] = None
        self.llm_response_queue: Optional[queue.Queue] = None
        self.llm_max_calls = 5
        self.llm_calls_this_turn = 0
        # Per-floor scorecard: what the last floor cost each side of the argument.
        self.dm_context = self._new_dm_context()
        
        # Entity story attributes
        self.clue_murals: Dict[Tuple[int, int], str] = {}
        self._shown_murals: Set[Tuple[int, int]] = set()
        # Story layer: words live in the module, systems stay story-blind.
        self.story = PRISON
        # The garrison's command channel (barks) and the player's codex.
        self.bark_channel = BarkChannel()
        self.bark_codex: Optional[BarkCodex] = None
        self._final_challenge_entity: Optional[Entity] = None
        self._final_defeated: bool = False
    
    @property
    def console(self):
        """Backward-compatible access to the underlying tcod console."""
        if self.renderer is not None and hasattr(self.renderer, '_console'):
            return self.renderer._console
        return None
    
    def initialize(self):
        # Keep display dimensions in sync when tests or callers override config.
        self.config['display'].setdefault('width', CONFIG['display']['width'])
        self.config['display'].setdefault('height', CONFIG['display']['height'])
        self.config['display'].setdefault('renderer', CONFIG['display']['renderer'])
        self.config['display'].setdefault('tileset', CONFIG['display']['tileset'])
        self.config['dungeon'].setdefault('width', CONFIG['dungeon']['width'])
        self.config['dungeon'].setdefault('height', CONFIG['dungeon']['height'])
        self.config['dungeon'].setdefault('max_rooms', CONFIG['dungeon']['max_rooms'])
        self.config['dungeon'].setdefault('room_min_size', CONFIG['dungeon']['room_min_size'])
        self.config['dungeon'].setdefault('room_max_size', CONFIG['dungeon']['room_max_size'])
        self.screen_width = self.config['display']['width']
        self.screen_height = self.config['display']['height']
        
        # Rebuild the dungeon generator after config overrides so tests and callers
        # that construct Game() then replace game.config do not use stale defaults.
        self.dungeon_generator = DungeonGenerator(self.config)
        
        # Initialize Ollama
        self.ollama = EmbeddedOllama(
            self.config['llm']['model'],
            keep_alive=self.config['llm'].get('keep_alive', '2h'),
            num_ctx=self.config['llm'].get('num_ctx', 4096),
        )
        if not self.ollama.start():
            self.add_message("Warning: Could not start Ollama. Using fallback content.")
        elif self.config['llm'].get('auto_pull_model', True):
            if not self.ollama.ensure_model():
                self.add_message("Warning: Could not ensure model. Using fallback content.")
        
        # Initialize cache
        self.cache = ContentCache(CACHE_PATH / "content.db")
        
        # Initialize content generator
        self.content_generator = ContentGenerator(self.ollama, self.cache, self.config)
        
        # Start LLM worker thread
        self.llm_thread = threading.Thread(target=local_llm_worker, args=(self.ollama,), daemon=True)
        self.llm_thread.start()
        
        # Initialize agent turn processor
        self.turn_processor = AgentTurnProcessor(self)
        self.turn_processor.set_llm_queues(llm_request_queue, llm_response_queue)
        
        # Initialize DM LLM integration
        dm_config = self.config.get('dungeon_master', {})
        self.dm_enabled = dm_config.get('enabled', False)
        self.llm_logger = LLMLogger(log_path=dm_config.get('log_path', 'logs/llm_activity.json'))
        self.llm_request_queue = queue.Queue(maxsize=50)
        self.llm_response_queue = queue.Queue(maxsize=50)
        self.llm_max_calls = dm_config.get('max_calls_per_turn', 5)
        self.llm_calls_this_turn = 0
        
        if self.dm_enabled:
            # The DM shares the game's model, context, and keep_alive so both
            # clients ask Ollama for the same resident copy of the model.
            ollama_service = OllamaService(
                base_url=dm_config.get('ollama_endpoint', 'http://localhost:11434'),
                model=dm_config.get('model', self.config['llm']['model']),
                keep_alive=self.config['llm'].get('keep_alive', '2h'),
                num_ctx=self.config['llm'].get('num_ctx', 4096),
            )
            level_design = LevelDesignService(self.llm_logger, ollama_service)
            self.dm_agent = DungeonMasterAgent(ollama_service, level_design, self.llm_logger)
            # Set entity memory path from config if provided
            entity_memory_path = dm_config.get('entity_memory_path', 'cache/entity_memory.json')
            self.dm_agent._entity_memory_path = entity_memory_path
            self.dm_agent._entity_memory = EntityMemory.load(entity_memory_path)
            # Set run theme once per run (reads logs + memory, asks LLM for theme/mood)
            self.dm_agent.set_run_theme()
            self.llm_worker = threading.Thread(target=llm_worker_func, args=(
                self.llm_request_queue, self.llm_response_queue,
                self.dm_agent, self.llm_logger, self.llm_max_calls
            ), daemon=True)
            self.llm_worker.start()
        
        # Initialize tcod
        tileset_path = ASSETS_PATH / "tilesets" / self.config['display']['tileset']
        if not tileset_path.exists():
            raise FileNotFoundError(f"Tileset not found: {tileset_path}")
        
        # Create appropriate renderer based on config.
        self.renderer = create_renderer(self.config, self.config['display']['renderer'])
        
        # Keep context for compatibility with other parts of the code
        if hasattr(self.renderer, '_context'):
            self.context = self.renderer._context
        else:
            self.context = None
        
        self.ui = UI(self.renderer, self.config)
        self.input_handler = InputHandler(self.config)
        
        # New game or load
        self.new_game()
    
    def new_game(self):
        # A run starts with no floor history; the DM has not seen this delver yet.
        self.dm_context = self._new_dm_context()
        # Character creation would go here
        self.create_player()
        self.generate_level(1, "main")
        self.turn = 0
        self.state.turn = 0
        self.add_message("Welcome to DarkDelve! Press ESC for menu.")
        self.add_message(f"Objective: {self.objective_text()}")

    def objective_text(self) -> str:
        """Return the run's win condition for the HUD, message log, and API."""

        return self.story.objective_text
    
    def create_player(self):
        class_config = self.config['classes'][self.state.player_class]
        
        self.player = Entity(
            x=0, y=0,
            char="@", color=COLORS['player'],
            name=self.state.player_name,
            blocks=True,
            hp=class_config['hp_per_level'] + class_config['stats']['con'],
            max_hp=class_config['hp_per_level'] + class_config['stats']['con'],
            power=5, defense=2, speed=100,
            intel_tier=3, is_commander=False,
            stats=class_config['stats'].copy(),
            level=1, xp=0, xp_to_next=100,
            skill_points=0,
            nutrition=self.config['gameplay']['max_nutrition'],
            max_nutrition=self.config['gameplay']['max_nutrition'],
            inventory=Inventory(max_weight=100),
        )
        
        # P4 FIX: Attach Fuzion fields to runtime player Entity for save/load round-trip
        from src.domain.value_objects.fuzion_stats import PrimaryCharacteristics, DerivedCharacteristics, SkillSet
        self.player.characteristics = PrimaryCharacteristics()
        self.player.derived = DerivedCharacteristics.from_primary(self.player.characteristics)
        self.player.skill_set = SkillSet.everyman()
        
        # Add starting gear
        for gear_id in class_config['start_gear']:
            item = self.create_item_by_id(gear_id)
            if item:
                self.player.inventory.add_item(item)
                # Auto-equip
                if item.item_type in (ItemType.WEAPON, ItemType.ARMOR):
                    slots = self.player.inventory._get_valid_slots_for_item(item)
                    if slots:
                        self.player.inventory.equip(item.id, slots[0])
    
    def create_item_by_id(self, item_id: str) -> Optional[Item]:
        # Check default items with case-insensitive lookup.
        # Config uses "iron_longsword" format, items use "Iron Longsword".
        def _normalize(s: str) -> str:
            return s.lower().replace(" ", "_").replace("(", "").replace(")", "")
        target = _normalize(item_id)
        default_items = create_default_items("martial")
        for item in default_items:
            if _normalize(item.id) == target:
                return item
        return None
    
    def generate_level(self, depth: int, branch: str):
        # Close the floor we are leaving before the state moves to the new depth.
        previous_depth = getattr(self.state, "depth", 0)
        if depth != previous_depth:
            # A siphon node is a one-pass offer: walk out and the den seals.
            self._close_stone_den(previous_depth)

        # Only a descent records: regenerating the same floor, or climbing, is not
        # a new data point for the DM.
        if (depth > 1 and previous_depth == depth - 1
                and getattr(self, "dungeon_map", None) is not None):
            self._record_level_performance()

        self.state.depth = depth
        self.state.branch = branch
        
        # Use specialized floor 1 generator for entrance level
        if depth == 1:
            self._generate_floor1()
        else:
            self._generate_standard_level(depth, branch)

        self._begin_floor_tracking()
    
    def _generate_floor1(self):
        """Generate floor 1 (dungeon entrance) with specialized layout."""
        from src.application.services.floor1_generator import Floor1Generator
        from src.application.services.floor1_spawner import Floor1Spawner
        
        # Generate floor data
        floor1_gen = Floor1Generator(self.config)
        floor1_data = floor1_gen.generate()
        
        # Apply map
        self.dungeon_map = floor1_data.dungeon_map
        self.stair_down_pos = floor1_data.stair_down
        self.stair_up_pos = floor1_data.entrance  # Go back up = entrance
        
        # Place player at entrance
        self.player.x, self.player.y = floor1_data.entrance
        self.player.home_position = floor1_data.entrance
        
        # Spawn entities
        spawner = Floor1Spawner(self.player, self.config, self.dungeon_map)
        self.entities = [self.player]
        self.entities.extend(spawner.spawn_all(floor1_data, None))
        
        # Generate minimal items (most loot is in dens)
        items = self.content_generator.generate_items("martial", 5, depth=1)
        for item in items:
            for _ in range(20):
                x = random.randint(1, self.dungeon_map.shape[0] - 2)
                y = random.randint(1, self.dungeon_map.shape[1] - 2)
                # Only place on floor, not on entities, and not on main path
                main_path_set = set(floor1_data.main_path)
                if (not self.dungeon_map[x, y]
                        and not any(e.x == x and e.y == y for e in self.entities)
                        and (x, y) not in main_path_set):
                    entity = Entity(
                        x=x, y=y,
                        char=item.symbol, color=COLORS['item'],
                        name=item.name, blocks=False,
                        hp=1, max_hp=1, power=0, defense=0,
                        speed=0, intel_tier=0, is_commander=False,
                    )
                    entity.item = item
                    self.entities.append(entity)
                    break

        # Register AI agents for floor 1 monsters
        for entity in self.entities:
            if entity is self.player:
                continue
            if getattr(entity, 'is_commander', False):
                agent = CommanderAgent(entity, home_position=(entity.x, entity.y))
            else:
                agent = RandomAgent(entity, agent_type=AgentType.MONSTER)
            self.agent_manager.register_agent(agent)
        
        # Request behavior scripts from LLM for non-player entities
        if self.dm_enabled and self.config.get('dungeon_master', {}).get('enable_behavior_generation', True):
            for entity in self.entities:
                if entity is self.player:
                    continue
                if not hasattr(entity, 'behavior_script'):
                    perception = self._get_perception_for_entity(entity)
                    self.llm_request_queue.put({
                        'type': 'behavior',
                        'entity_id': entity.id,
                        'mob_type': getattr(entity, 'mob_type', 'default'),
                        'perception': perception.as_dict() if perception else {},
                        'social_context': '',
                        'valid_conditions': ['can_see_player', 'can_hear_player', 'health_below', 'in_combat'],
                        'valid_actions': ['attack', 'flee', 'patrol', 'wait'],
                        'turn_number': self.turn,
                        'prompt_summary': f'Behavior for {entity.name}',
                    })

        # Initialize energy system
        self.energy_system = EnergySystem()
        for entity in self.entities:
            initial_energy = 100 if entity is self.player else 0
            self.energy_system.add_entity(entity, initial_energy=initial_energy)
        
        # Initialize FOV - reset explored state for new level
        self.fov_system.explored = None
        self.fov = self.fov_system.compute(self.dungeon_map, self.player.x, self.player.y)
        self.explored = self.fov_system.explored.copy()
        
        self._setup_bark_squads()
        self.add_message("You enter the dungeon entrance. The air smells of damp stone and something rotten.")
    
    def _generate_standard_level(self, depth: int, branch: str):
        """Generate standard dungeon level (depth > 1)."""
        # The Guardian's ledger is the floor's budget; read it before anything is built.
        stones_taken = getattr(self.state, "stones_taken", 0)
        if not isinstance(stones_taken, int):
            stones_taken = 0
        pressure = GuardianLedger(stones_taken=stones_taken).pressure

        # The DM designs the floor as intent (strategy/tone/goal) before it exists.
        # FloorPlanDirector validates it and falls back to no change on any failure.
        self.floor_plan = FloorPlan.standard()
        if self.dm_enabled:
            self.floor_plan = FloorPlanDirector(self.dm_agent).plan(
                depth=depth, branch=branch, pressure=pressure,
                theme=self.dm_agent.get_theme(), mood=self.dm_agent.get_mood(),
                stones_taken=stones_taken,
                player_power=getattr(self.player, "power", 0),
                last_floor=self._last_floor_context(),
            )
            EntityStoryTelemetry.emit_floor_plan(
                depth, self.floor_plan.strategy, self.floor_plan.tone,
                self.floor_plan.goal, pressure,
            )
            if self.floor_plan.goal:
                self.add_message(f"Floor goal: {self.floor_plan.goal}")

        # Generate theme
        self.current_theme = self.content_generator.generate_level_theme(
            depth, branch,
            entity_theme=self.dm_agent.get_theme() if self.dm_enabled else "",
            entity_mood=self.dm_agent.get_mood() if self.dm_enabled else ""
        )
        self.add_message(f"Entering {self.current_theme.name}: {self.current_theme.description}")

        # TASK_DEPTH_THEME: group levels by the monster types that live there.
        self.current_theme.monster_theme = monster_theme_for_depth(depth)
        
        # Emit entity mood telemetry at each depth
        if self.dm_enabled:
            EntityStoryTelemetry.emit_entity_mood(depth, self.dm_agent.get_mood(), self.dm_agent.get_theme())
        
        # Generate dungeon
        (self.dungeon_map, _, player_start, stair_down, stair_up, rooms) = \
            self.dungeon_generator.generate_level(depth, branch, self.current_theme)
        self.stair_down_pos = stair_down
        self.stair_up_pos = stair_up
        
        # Generate monsters inside the Guardian's denial budget: more stones taken
        # leaves less denial, so the next floor is measurably quieter.
        roster = self.content_generator.generate_monster_roster(
            self.current_theme.monster_theme, depth, pressure=pressure)
        
        # Spawn entities
        self.entities = [self.player]
        
        # Ensure player starts on a walkable position
        if self.dungeon_map[player_start[0], player_start[1]]:
            print(f"WARNING: Player start position {player_start} is a wall, finding walkable position...")
            # Find the nearest walkable position
            found_walkable = False
            for radius in range(1, 20):
                for dx in range(-radius, radius + 1):
                    for dy in range(-radius, radius + 1):
                        new_x, new_y = player_start[0] + dx, player_start[1] + dy
                        if (0 <= new_x < self.dungeon_map.shape[0] and
                            0 <= new_y < self.dungeon_map.shape[1] and
                            not self.dungeon_map[new_x, new_y]):
                            player_start = (new_x, new_y)
                            print(f"Found walkable position: {player_start}")
                            found_walkable = True
                            break
                    if found_walkable:
                        break
                if found_walkable:
                    break
            
            # If no walkable position found, search the entire map
            if not found_walkable:
                print("WARNING: Could not find walkable position near start, searching entire map...")
                for x in range(self.dungeon_map.shape[0]):
                    for y in range(self.dungeon_map.shape[1]):
                        if not self.dungeon_map[x, y]:
                            player_start = (x, y)
                            print(f"Found walkable position: {player_start}")
                            found_walkable = True
                            break
                    if found_walkable:
                        break
            
            # If still no walkable position, carve a floor at the player's position
            if not found_walkable:
                print("WARNING: No walkable positions found, carving floor at player position...")
                self.dungeon_map[player_start[0], player_start[1]] = False
        
        self.player.x, self.player.y = player_start
        self.player.home_position = player_start
        
        # TASK_DEPTH_THEME: Level 2 is a goblin HOME — deliberate placement.
        is_goblin_home = (depth == 2 and self.current_theme.monster_theme == "goblin")
        if is_goblin_home:
            self._populate_goblin_home(rooms, roster, self.stair_up_pos, self.stair_down_pos)
            # home is placed deliberately; light random fill
            scatter_count = scale_spawn_count(random.randint(3, 5), pressure, self.floor_plan)
        else:
            scatter_count = scale_spawn_count(random.randint(8, 15), pressure, self.floor_plan)

        # Spawn monsters in rooms
        for _ in range(scatter_count):
            template = random.choice(list(roster.mobs.values()))
            # Find valid spawn position
            for _ in range(50):
                x = random.randint(1, self.dungeon_map.shape[0] - 2)
                y = random.randint(1, self.dungeon_map.shape[1] - 2)
                if not self.dungeon_map[x, y] and not any(e.x == x and e.y == y for e in self.entities):
                    self._spawn_monster(template, x, y)
                    break
        
        # Generate items from the point budget: depth and pressure set the power.
        items = self.content_generator.generate_items(
            self.current_theme.loot_theme,
            item_count_for_floor(10, self.floor_plan),
            depth=depth,
            pressure=pressure,
            power_scale=self.floor_plan.config.item_power_scale,
        )
        for item in items:
            for _ in range(20):
                x = random.randint(1, self.dungeon_map.shape[0] - 2)
                y = random.randint(1, self.dungeon_map.shape[1] - 2)
                # FIX: Spawn items on floors (False), not walls (True)
                if not self.dungeon_map[x, y] and not any(e.x == x and e.y == y for e in self.entities):
                    entity = Entity(
                        x=x, y=y,
                        char=item.symbol, color=item.color if hasattr(item, 'color') else COLORS['item'],
                        name=item.name, blocks=False,
                        hp=1, max_hp=1, power=0, defense=0,
                        speed=0, intel_tier=0, is_commander=False,
                    )
                    entity.item = item
                    self.entities.append(entity)
                    break

        # A siphon node on selected floors: optional, telegraphed and guarded.
        self._place_stone_den(rooms, roster, depth)

        # Register AI agents for floor 1 monsters
        for entity in self.entities:
            if entity is self.player:
                continue
            if getattr(entity, 'is_commander', False):
                agent = CommanderAgent(entity, home_position=(entity.x, entity.y))
            else:
                agent = RandomAgent(entity, agent_type=AgentType.MONSTER)
            self.agent_manager.register_agent(agent)

        # Initialize energy system
        self.energy_system = EnergySystem()
        for entity in self.entities:
            initial_energy = 100 if entity is self.player else 0
            self.energy_system.add_entity(entity, initial_energy=initial_energy)
        
        self._setup_bark_squads()

        # Place clues (display-only, never mutates player)
        if self.dm_enabled:
            self._place_clue_directives(depth, branch, self.floor_plan)
        
        # Final challenge at the very bottom
        if depth == FINAL_CHALLENGE.depth and FINAL_CHALLENGE.save_flag not in self.state.flags:
            self._spawn_final_challenge()
        
        # Initialize FOV - reset explored state for new level
        self.fov_system.explored = None
        self.fov = self.fov_system.compute(self.dungeon_map, self.player.x, self.player.y)
        self.explored = self.fov_system.explored.copy()
        self._reveal_clues()
    
    def _place_clue_directives(self, depth: int, branch: str,
                               plan: Optional[FloorPlan] = None) -> None:
        """Place subtle in-world clues (display-only, never mutates player stats/flags)."""
        if not self.dm_enabled:
            return
        configured = self.config.get('entity', {}).get('clue_max_per_level', 3)
        max_clues = plan.config.clue_count if plan is not None else configured
        directives = self.dm_agent.generate_clue_directives(
            depth, branch, max_clues=max_clues,
            floor_goal=plan.goal if plan else "",
            tone=plan.tone if plan else "",
        )
        if not directives:
            # No model (or a failed call): the story banks still fill the floor.
            directives = self._story_clue_directives(depth, max_clues)
        for d in directives:
            self._spawn_clue(d)
            self.dm_agent.get_entity_memory().add_clue(d.text)
            self.dm_agent.get_entity_memory().persist(self.dm_agent._entity_memory_path)
            EntityStoryTelemetry.emit_clue_placed(depth, d.kind, d.text)

    def _story_clue_directives(self, depth: int, max_clues: int) -> List[ClueDirective]:
        """Deterministic clues from the story module, used when no model answers."""
        kinds = ("note", "mural", "bark")
        return [
            ClueDirective(kind=kinds[i % len(kinds)], text=text, depth=depth)
            for i, text in enumerate(self.story.clues_for_depth(depth)[:max_clues])
        ]

    def _reveal_clues(self) -> None:
        """Render murals and clue barks the player can see, once each."""
        fov = self.fov
        if fov is None:
            return
        shape = getattr(fov, "shape", None)
        if not (isinstance(shape, tuple) and len(shape) == 2):
            return  # not a FOV array (e.g. a stubbed game in tests)
        for (mx, my), text in self.clue_murals.items():
            if (mx, my) in self._shown_murals:
                continue
            if shape is not None and (mx >= shape[0] or my >= shape[1]):
                continue
            if bool(fov[mx, my]):
                self.add_message(f"Carving: {text}")
                self._shown_murals.add((mx, my))
        for entity in self.entities:
            text = getattr(entity, "bark_text", None)
            if not text or getattr(entity, "bark_shown", True):
                continue
            if shape is not None and (entity.x >= shape[0] or entity.y >= shape[1]):
                continue
            if bool(fov[entity.x, entity.y]):
                self.add_message(f"{entity.name}: {text}")
                entity.bark_shown = True
    
    def _spawn_clue(self, d: ClueDirective) -> None:
        """Spawn a display-only clue entity (note/mural/bark)."""
        # Find a free floor tile
        x, y = self._find_free_floor()
        if x is None:
            return
        if d.kind == "note":
            e = Entity(x=x, y=y, char='?', color=COLORS['item'], name="scrawled note",
                       blocks=False, hp=1, max_hp=1, power=0, defense=0, speed=0,
                       intel_tier=0, is_commander=False)
            e.note_text = d.text
            e.is_clue = True
            self.entities.append(e)
        elif d.kind == "mural":
            self.clue_murals[(x, y)] = d.text
        elif d.kind == "bark":
            # Attach to an existing mob of target_mob if present, else any mob
            target = next((m for m in self.entities
                           if m is not self.player and getattr(m, 'mob_type', '') == d.target_mob), None) \
                  or next((m for m in self.entities if m is not self.player), None)
            if target is not None:
                target.bark_text = d.text
                target.bark_shown = False
    
    def _find_free_floor(self) -> tuple:
        """Find a random floor tile not occupied by an entity."""
        import random
        for _ in range(100):
            x = random.randint(1, self.dungeon_map.shape[0] - 2)
            y = random.randint(1, self.dungeon_map.shape[1] - 2)
            if not self.dungeon_map[x, y] and not any(e.x == x and e.y == y for e in self.entities):
                return x, y
        return None, None

    def _is_free_floor(self, x: int, y: int) -> bool:
        if x < 0 or y < 0:
            return False
        if x >= self.dungeon_map.shape[0] or y >= self.dungeon_map.shape[1]:
            return False
        return (not self.dungeon_map[x, y]) and not any(
            e.x == x and e.y == y for e in self.entities)

    def _find_valid_near(self, x: int, y: int, max_radius: int = 3):
        if self._is_free_floor(x, y):
            return (x, y)
        for r in range(1, max_radius + 1):
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    nx, ny = x + dx, y + dy
                    if self._is_free_floor(nx, ny):
                        return (nx, ny)
        return (None, None)

    def _spawn_monster(self, template, x: int, y: int):
        tier_speed_scale = {
            MobTier.MINION: 0.50, MobTier.SOLDIER: 0.60,
            MobTier.ELITE: 0.70, MobTier.BOSS: 0.80,
        }
        speed_scale = tier_speed_scale.get(template.tier, 0.50)
        tier_based_speed = max(1, int(self.player.speed * speed_scale))
        monster_speed = max(template.speed, tier_based_speed)
        entity = Entity(
            x=x, y=y, char=template.symbol, color=template.color,
            name=template.name, blocks=True,
            hp=template.hp, max_hp=template.hp,
            power=template.power, defense=template.defense,
            speed=monster_speed,
            intel_tier=self._tier_value(template.tier),
            is_commander=template.tier == MobTier.BOSS,
        )
        entity.home_position = (x, y)
        self.entities.append(entity)
        if template.tier == MobTier.BOSS:
            agent = CommanderAgent(entity, home_position=(x, y))
        else:
            agent = RandomAgent(entity, agent_type=AgentType.MONSTER)
        self.agent_manager.register_agent(agent)
        return entity

    def _spawn_monster_near(self, template, pos, max_radius: int = 3):
        x, y = self._find_valid_near(pos[0], pos[1], max_radius)
        if x is None:
            return None
        return self._spawn_monster(template, x, y)

    def _room_containing(self, pos, rooms):
        x, y = pos
        for (x1, y1, x2, y2, cx, cy) in rooms:
            if x1 <= x <= x2 and y1 <= y <= y2:
                return (x1, y1, x2, y2, cx, cy)
        return None

    @staticmethod
    def _stone_flag(depth: int) -> str:
        return f"siphoned_depth_{depth}"

    @staticmethod
    def _stone_forfeit_flag(depth: int) -> str:
        return f"siphon_forfeit_depth_{depth}"

    def _stone_closed(self, depth: int) -> bool:
        """A node is spent once claimed, or lost once its den was walked away from."""
        return (self._stone_flag(depth) in self.state.flags
                or self._stone_forfeit_flag(depth) in self.state.flags)

    def _close_stone_den(self, depth: int) -> None:
        """Seal an unclaimed node behind the delver: one offer per descent."""
        if not should_place_stone(depth) or self._stone_closed(depth):
            return
        if not any(getattr(e, "is_stone", False)
                   for e in getattr(self, "entities", ())):
            return
        self.state.flags.add(self._stone_forfeit_flag(depth))
        text = self.story.stone.forfeit_text
        if text:
            self.add_message(text)

    def _place_stone_den(self, rooms, roster, depth: int) -> None:
        """Place one guarded siphon node on a selected floor.

        The node is a floor item, so save/load, pickup and agent setup already
        treat it as scenery; ``is_stone`` marks the special claim path. A depth
        whose node was claimed or abandoned never grows another.
        """
        if not should_place_stone(depth):
            return
        if self._stone_closed(depth):
            return

        stair_rooms = set()
        for stair in (getattr(self, "stair_up_pos", None),
                      getattr(self, "stair_down_pos", None)):
            if stair is None:
                continue
            room = self._room_containing(stair, rooms)
            if room is not None:
                stair_rooms.add(room)
        candidates = [room for room in rooms if room not in stair_rooms]
        if not candidates:
            return

        px, py = self.player.x, self.player.y
        room = max(candidates,
                   key=lambda r: (r[4] - px) ** 2 + (r[5] - py) ** 2)
        pos = self._find_valid_near(room[4], room[5], 3)
        if pos is None:
            return
        x, y = pos

        node = Entity(
            x=x, y=y, char="*", color=(120, 220, 255),
            name=self.story.stone.name, blocks=False,
            hp=1, max_hp=1, power=0, defense=0, speed=0,
            intel_tier=0, is_commander=False,
        )
        node.item = Item(
            id=f"siphon_{depth}",
            name=self.story.stone.name,
            item_type=ItemType.MISC,
            symbol="*",
            weight=0,
            description=self.story.stone.claim_text,
        )
        node.is_stone = True
        node.stone_depth = depth
        self.entities.append(node)

        # Two den guards, snapped to free tiles around the node. The node is
        # readable from the doorway; the guards make it a choice, not an ambush.
        if getattr(roster, "mobs", None):
            for _ in range(2):
                guard_pos = self._find_valid_near(x, y, 2)
                if guard_pos is None:
                    break
                template = random.choice(list(roster.mobs.values()))
                self._spawn_monster(template, guard_pos[0], guard_pos[1])

    def _claim_stone(self, entity) -> None:
        """Siphon a node: one ledger point, one per-depth flag, never loot."""
        depth = int(getattr(entity, "stone_depth", 0)
                    or getattr(self.state, "depth", 0) or 0)
        flag = self._stone_flag(depth)
        if flag not in self.state.flags:
            self.state.stones_taken = int(
                getattr(self.state, "stones_taken", 0) or 0) + 1
            self.state.flags.add(flag)
        self.add_message(f"You prise the {self.story.stone.name} free.")
        self.add_message(self.story.stone.claim_text)
        self.entities.remove(entity)
        self.energy_system.remove_entity(entity)
        EntityStoryTelemetry.emit_stone_claimed(
            depth, int(getattr(self.state, "stones_taken", 0) or 0))

    def _populate_goblin_home(self, rooms, roster, stair_up, stair_down):
        plan = plan_goblin_home_layout(rooms, stair_up, stair_down, roster, rng=random)
        for p in plan:
            tpl = roster.mobs.get(p.template_key) or next(iter(roster.mobs.values()))
            self._spawn_monster_near(tpl, (p.x, p.y))
            if p.role == "supply" and random.random() < 0.5:
                self._spawn_supply_item_near((p.x, p.y))

    def _spawn_supply_item_near(self, pos):
        x, y = self._find_valid_near(pos[0], pos[1], 2)
        if x is None:
            return
        item = Item(f"ration_{uuid.uuid4().hex[:6]}", "ration", ItemType.FOOD, ",",
                    2, 10, special_effect="nutrition", effect_strength=300,
                    description="Goblin provisions.")
        entity = Entity(x=x, y=y, char=item.symbol, color=COLORS['item'],
                        name=item.name, blocks=False, hp=1, max_hp=1,
                        power=0, defense=0, speed=0, intel_tier=0, is_commander=False)
        entity.item = item
        self.entities.append(entity)

    def _spawn_final_challenge(self) -> None:
        """Spawn the Warden at depth 26 (FinalChallengeSpec)."""
        from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
        spec = FINAL_CHALLENGE
        # Check if already defeated
        if spec.save_flag in self.state.flags:
            return
        # Place near stair_down or center
        x, y = self.stair_down_pos or (self.dungeon_map.shape[0] // 2, self.dungeon_map.shape[1] // 2)
        # Ensure it's a floor tile
        if self.dungeon_map[x, y]:
            x, y = self._find_free_floor()
            if x is None:
                return
        e = Entity(x=x, y=y, char='W', color=(255, 0, 0), name=spec.name, blocks=True,
                   hp=spec.hp, max_hp=spec.hp, power=spec.power, defense=spec.defense,
                   speed=spec.speed, intel_tier=4, is_commander=True,
                   skills=list(spec.abilities))
        e.is_final_challenge = True
        self.entities.append(e)
        from src.domain.agents.commander_agent import CommanderAgent
        self.agent_manager.register_agent(CommanderAgent(e, home_position=(x, y)))
        self._final_challenge_entity = e
        self.add_message(f"A massive presence blocks the way: {spec.name}!")
    
    def _on_final_challenge_defeated(self) -> None:
        """Called when the final challenge entity dies."""
        self._final_defeated = True
        from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
        self.state.flags.add(FINAL_CHALLENGE.save_flag)
        if self.dm_enabled and self.dm_agent is not None:
            mem = self.dm_agent.get_entity_memory()
            mem.final_challenge_beaten = True
            mem.persist(self.dm_agent._entity_memory_path)
        self.add_message("The Warden falls. The way to the entity is open.")
        self._trigger_endgame()
    
    def _trigger_endgame(self) -> None:
        """Present the two-branch endgame choice and resolve it."""
        from src.application.services.endgame_service import EndgameService
        from src.domain.services.entity_story_telemetry import EntityStoryTelemetry
        options = EndgameService.present_options()
        # Console: show menu; automated playtest: read self.endgame_choice ("A"/"B"/"leave"/"free")
        choice = getattr(self, 'endgame_choice', None) or self._prompt_endgame_console(options)
        memory = (
            self.dm_agent.get_entity_memory()
            if self.dm_enabled and self.dm_agent is not None
            else EntityMemory()
        )
        result = EndgameService.resolve_choice("free" if choice in ("B", "free") else "leave",
                                                memory)
        if self.dm_enabled and self.dm_agent is not None:
            memory.persist(self.dm_agent._entity_memory_path)
        EntityStoryTelemetry.emit_endgame_choice(result.choice, result.set_hostile, result.freed)
        if result.freed:
            self.add_message("You free the entity. The dungeon exhales and goes still.")
        else:
            self.add_message("You leave the entity bound. It will remember.")
        # Killing the Warden is the goal; the run ends in victory, not a restart.
        self.victory()
    
    def _prompt_endgame_console(self, options: dict) -> str:
        """Console prompt for endgame choice (blocking)."""
        self.add_message("=== THE ENTITY'S FATE ===")
        for k, v in options.items():
            self.add_message(f"  [{k}] {v}")
        self.add_message("Choose A or B:")
        # In a real console game, this would block for input.
        # For automated playtests, self.endgame_choice is pre-set.
        return "A"  # default fallback
    
    def _restart_run(self) -> None:
        """Full fresh start: new dungeon, same persistent EntityMemory on disk."""
        from src.domain.value_objects.final_challenge import FINAL_CHALLENGE
        self.state.flags.discard(FINAL_CHALLENGE.save_flag)  # run flag cleared; memory keeps beaten=True
        self.new_game()
    
    def _tier_value(self, tier: MobTier) -> int:
        return {"minion": 1, "soldier": 2, "elite": 3, "boss": 4}.get(tier.value, 1)
    
    def run(self):
        self.initialize()
        
        try:
            while self.running and self.player.is_alive:
                self.main_loop()
        except KeyboardInterrupt:
            pass
        except Exception as e:
            # Print full traceback with line numbers for debugging
            print(f"\n\n=== GAME CRASHED ===")
            print(f"Error: {e}")
            print(f"\nTraceback:")
            traceback.print_exc()
            print(f"=== END CRASH ===\n")
        finally:
            self.cleanup()

    def main_loop(
        self,
        action: Optional[str] = None,
        render_to_stdout: bool = True,
        frame_text: Optional[str] = None,
    ) -> Optional[str]:
        try:
            # Advance energy for all actors once per tick, then process all ready actors
            self.energy_system.tick_energy()

            # Process all actors that have enough energy (player + monsters)
            # The player acts first if ready, then all monsters in energy order
            actors_processed = 0
            max_actors_per_tick = len(self.entities) * 2  # safety limit
            player_acted_this_frame = False

            while actors_processed < max_actors_per_tick:
                # Skip the player on subsequent iterations to prevent duplicate picks
                skip = self.player if player_acted_this_frame else None
                actor = self.energy_system.next_actor(skip_entity=skip)
                if not actor:
                    break

                if actor is self.player:
                    player_acted_this_frame = True
                    self.turn += 1
                    self.state.turn = self.turn
                    self.combat_log.new_turn()

                    # Render before input so the agent sees the current state.
                    if frame_text is None:
                        frame_text = self.render_frame_text()
                    if render_to_stdout:
                        self.renderer.present()

                    if action is None:
                        # Handle input
                        events = self._wait_for_events()
                        for event in events:
                            if self.input_handler.handle_event(event, self.player, self.dungeon_map, self.entities, self.state, self):
                                self.running = False
                                break
                    else:
                        if self.process_action(action):
                            self.running = False

                    if not self.running:
                        return frame_text

                    # Process player turn effects
                    self.player.tick_effects()
                    if self.config['gameplay'].get('hunger_enabled', True):
                        self.survival.tick(self.player)

                    # Check for level up
                    self.check_level_up()

                    actors_processed += 1
                else:
                    # Monster turn - a squad order takes priority over own AI.
                    if not self._take_bark_turn(actor):
                        agent = self.agent_manager.get_agent_for_entity(actor)
                        if agent and self.turn_processor:
                            # Use AgentTurnProcessor for agent-controlled entities
                            self.turn_processor.process_actor_turn(actor, agent)
                        else:
                            # Fall back to default AI
                            self.monster_turn(actor)
                    actor.tick_effects()
                    actors_processed += 1

            # Render after all monster turns so the player can see movement
            if render_to_stdout and actors_processed > 0:
                self.renderer.present()

            # The garrison talks: leaders bark orders, scouts report back.
            self._run_barks()

            # Process LLM responses (for DM LLM integration)
            if self.dm_enabled:
                self.llm_calls_this_turn = 0  # reset per turn
                self._process_llm_responses()

            # Process LLM responses (for commander entities that use the legacy system)
            process_llm_responses(self.entities)

            # Execute commander actions (for commanders using the legacy LLM system)
            for entity in self.entities:
                if entity.is_alive and entity.is_commander and entity.current_command:
                    action, target = interpret_commander_action(entity, self.player, self.dungeon_map, self.entities)
                    if action == "ATTACK" and target:
                        path = find_path((entity.x, entity.y), target, self.dungeon_map, self.entities)
                        if len(path) > 1:
                            entity.move_to(path[1][0], path[1][1], self.dungeon_map, self.entities)
                            if path[1] == (self.player.x, self.player.y):
                                self.attack(entity, self.player)
                    elif action == "RETREAT" and target:
                        path = find_path((entity.x, entity.y), target, self.dungeon_map, self.entities)
                        if len(path) > 1:
                            entity.move_to(path[1][0], path[1][1], self.dungeon_map, self.entities)
                    elif action == "DEFEND" and target:
                        path = find_path((entity.x, entity.y), target, self.dungeon_map, self.entities)
                        if len(path) > 1:
                            entity.move_to(path[1][0], path[1][1], self.dungeon_map, self.entities)

            # Update FOV
            self.fov = self.fov_system.compute(self.dungeon_map, self.player.x, self.player.y)
            self.explored = self.fov_system.explored.copy()
            self._reveal_clues()

            # Check final challenge defeat
            if getattr(self, '_final_challenge_entity', None) is not None \
               and not self._final_challenge_entity.is_alive \
               and not getattr(self, '_final_defeated', False):
                self._on_final_challenge_defeated()
            
            # Check win/lose
            if not self.player.is_alive:
                self.game_over()

            return frame_text
        except Exception as e:
            # Print full traceback with line numbers for debugging
            print(f"\n\n=== ERROR IN MAIN LOOP (turn {self.turn}) ===")
            print(f"Error: {e}")
            print(f"\nTraceback:")
            traceback.print_exc()
            print(f"=== END ERROR ===\n")
            self.running = False
            raise

    def process_action(self, action: str) -> bool:
        """Apply one library-supplied action without blocking for input.

        This mirrors the safe subset of [`InputHandler.handle_event()`](src/presentation/input_handler.py)
        that is useful for automated playtests. The ``i`` inventory action is
        intentionally treated as a no-op here so the library driver never enters
        the blocking inventory screen without a second input event.
        """

        normalized = (action or "").strip().lower()
        if not normalized:
            return False

        if normalized in {"\x03", "\x04", "\x1b"}:
            self.running = False
            return True

        if self.player is None:
            return False

        # Open menu action
        if normalized == "m":
            self.show_menu()
            return False

        # Handle menu navigation if menu is showing
        if self.showing_menu:
            if normalized in {"\x1b", "escape"}:
                self.showing_menu = False
                return False
            elif normalized in {"\x1b[a", "up"}:
                self.menu_selection = (self.menu_selection - 1) % 3
                return False
            elif normalized in {"\x1b[b", "down"}:
                self.menu_selection = (self.menu_selection + 1) % 3
                return False
            elif normalized in {"\r", "\n", "enter", " "}:
                if self.menu_selection == 0:
                    self.showing_menu = False
                elif self.menu_selection == 1:
                    self.save_and_quit()
                elif self.menu_selection == 2:
                    self.quit_no_save()
                return False

        if normalized in {"w", "a", "s", "d", "e", " ", "\r", "\n"}:
            dx, dy = 0, 0
            if normalized == "w":
                dy = -1
            elif normalized == "s":
                dy = 1
            elif normalized == "a":
                dx = -1
            elif normalized == "d":
                dx = 1

            if dx or dy:
                new_x = self.player.x + dx
                new_y = self.player.y + dy
                target_entity = None
                for entity in self.entities:
                    if (
                        entity is not self.player
                        and entity.is_alive
                        and entity.x == new_x
                        and entity.y == new_y
                        and entity.blocks
                    ):
                        target_entity = entity
                        break

                if target_entity:
                    self.attack(self.player, target_entity)
                elif self.dungeon_map is not None:
                    self.player.move_to(new_x, new_y, self.dungeon_map, self.entities)
            return False

        if normalized in {",", "."}:
            self.pickup_item()
            return False

        if normalized == ">":
            self.use_stairs_down()
            return False

        if normalized == "<":
            self.use_stairs_up()
            return False

        return False

    def _active_console(self):
        """Return the console of the active renderer backend, if it has one."""

        # Try both _console (TileRenderer) and _root_console (ConsoleRenderer)
        console = getattr(self.renderer, "_console", None)
        if console is None:
            console = getattr(self.renderer, "_root_console", None)
        return console

    def console_frame_colors(self) -> List[str]:
        """Return the frame's per-cell foreground colours as hex rows.

        Row *y* holds six characters per column of row *y* in
        ``render_frame_text()``, so the colour of ``frames[y][x]`` is
        ``colors[y][6 * x:6 * x + 6]`` as ``rrggbb``. Text frames otherwise
        discard colour entirely, which makes lit and remembered tiles
        indistinguishable to anything reading the frame.
        """

        console = self._active_console()
        foreground = getattr(console, "fg", None) if console is not None else None
        if foreground is None:
            return []

        rows = []
        for y in range(console.height):
            cells = []
            for x in range(console.width):
                try:
                    red, green, blue = (int(value) for value in foreground[y][x][:3])
                except (TypeError, IndexError, ValueError):
                    cells.append("000000")
                    continue
                cells.append(f"{red:02x}{green:02x}{blue:02x}")
            rows.append("".join(cells))
        return rows

    def _console_text(self) -> str:
        """Return the current renderer console as plain text."""

        console = self._active_console()
        if console is None:
            return ""

        visible_width = console.width
        visible_height = console.height
        return "\n".join(
            "".join(chr(int(ch)) if int(ch) else " " for ch in row[:visible_width])
            for row in console.ch[:visible_height]
        )

    def _render_to_console(self) -> None:
        """Render the active game view into the current renderer console."""

        if self.renderer is None or self.ui is None:
            return
        if self.dungeon_map is None or self.fov is None or self.explored is None:
            return

        self.renderer.clear()
        self.ui.render_dungeon(self.dungeon_map, self.fov, self.explored, self.player)
        # Stairs before entities so the player glyph stays on top when standing
        # on a stair tile (see tests/test_stairs.py).
        self.ui.render_stairs(self.dungeon_map, self.fov, self.explored, self.player,
                              stair_down_pos=self.stair_down_pos, stair_up_pos=self.stair_up_pos)
        self.ui.render_entities(self.entities, self.fov, self.player)
        self.ui.render_ui(self.player, self.state, self.combat_log, self.turn, self)

    def render_frame_text(self) -> str:
        """Render the current view and return it as plain text without presenting."""

        self._render_to_console()
        return self._console_text()

    def _uses_console_renderer(self) -> bool:
        return hasattr(self.renderer, "_root_console") and not hasattr(self.renderer, "_context")

    def _wait_for_events(self) -> List[Any]:
        """Return blocking input events for the active renderer backend."""
        if self._uses_console_renderer():
            return self._wait_for_console_input()
        return tcod.event.wait()

    def _console_key_to_event(self, key: str) -> Optional[tcod.event.KeyDown]:
        keymap = {
            "w": (tcod.event.Scancode.W, tcod.event.KeySym.W),
            "a": (tcod.event.Scancode.A, tcod.event.KeySym.A),
            "s": (tcod.event.Scancode.S, tcod.event.KeySym.S),
            "d": (tcod.event.Scancode.D, tcod.event.KeySym.D),
            "e": (tcod.event.Scancode.E, tcod.event.KeySym.E),
            "i": (tcod.event.Scancode.I, tcod.event.KeySym.I),
            "c": (tcod.event.Scancode.C, tcod.event.KeySym.C),
            "g": (tcod.event.Scancode.G, tcod.event.KeySym.G),
            ",": (tcod.event.Scancode.COMMA, tcod.event.KeySym.COMMA),
            ".": (tcod.event.Scancode.PERIOD, tcod.event.KeySym.PERIOD),
            ">": (tcod.event.Scancode.PERIOD, tcod.event.KeySym.GREATER),
            "<": (tcod.event.Scancode.COMMA, tcod.event.KeySym.LESS),
            " ": (tcod.event.Scancode.SPACE, tcod.event.KeySym.SPACE),
            "\r": (tcod.event.Scancode.RETURN, tcod.event.KeySym.RETURN),
            "\n": (tcod.event.Scancode.RETURN, tcod.event.KeySym.RETURN),
            # Standard arrow keys (CSI sequences)
            "\x1b[A": (tcod.event.Scancode.UP, tcod.event.KeySym.UP),
            "\x1b[B": (tcod.event.Scancode.DOWN, tcod.event.KeySym.DOWN),
            "\x1b[C": (tcod.event.Scancode.RIGHT, tcod.event.KeySym.RIGHT),
            "\x1b[D": (tcod.event.Scancode.LEFT, tcod.event.KeySym.LEFT),
            # Application mode arrow keys (SS3 sequences)
            "\x1bOA": (tcod.event.Scancode.UP, tcod.event.KeySym.UP),
            "\x1bOB": (tcod.event.Scancode.DOWN, tcod.event.KeySym.DOWN),
            "\x1bOC": (tcod.event.Scancode.RIGHT, tcod.event.KeySym.RIGHT),
            "\x1bOD": (tcod.event.Scancode.LEFT, tcod.event.KeySym.LEFT),
            # Additional variants
            "\x1b[1;5A": (tcod.event.Scancode.UP, tcod.event.KeySym.UP),   # Ctrl+Up
            "\x1b[1;5B": (tcod.event.Scancode.DOWN, tcod.event.KeySym.DOWN), # Ctrl+Down
            "\x1b[1;5C": (tcod.event.Scancode.RIGHT, tcod.event.KeySym.RIGHT), # Ctrl+Right
            "\x1b[1;5D": (tcod.event.Scancode.LEFT, tcod.event.KeySym.LEFT),  # Ctrl+Left
            "\x1b": (tcod.event.Scancode.ESCAPE, tcod.event.KeySym.ESCAPE),
        }
        if key not in keymap:
            # Debug: log unknown keys
            print(f"DEBUG: Unknown key sequence: {repr(key)}")
            return None
        scancode, sym = keymap[key]
        return tcod.event.KeyDown(scancode=scancode, sym=sym, mod=tcod.event.Modifier.NONE)

    def _read_console_key(self) -> str:
        if sys.stdin.isatty():
            import select
            import termios
            import tty
            import os

            fd = sys.stdin.fileno()
            old_settings = termios.tcgetattr(fd)
            try:
                tty.setraw(fd)
                # Read first byte
                key = os.read(fd, 1).decode('utf-8', errors='ignore')
                if key == "\x1b":
                    # Read all available bytes immediately (non-blocking)
                    # Use a short timeout loop to catch the full escape sequence
                    import time
                    start_time = time.time()
                    while time.time() - start_time < 0.2:  # 200ms total timeout
                        ready, _, _ = select.select([fd], [], [], 0.01)
                        if ready:
                            more = os.read(fd, 1).decode('utf-8', errors='ignore')
                            if more:
                                key += more
                            else:
                                break
                        # If we have a complete escape sequence, break early
                        if key.endswith(('A', 'B', 'C', 'D', 'H', 'F', '~')) and len(key) >= 3:
                            break
                    # If we still only have \x1b, try one more blocking read
                    if key == "\x1b":
                        ready, _, _ = select.select([fd], [], [], 0.1)
                        if ready:
                            more = os.read(fd, 1).decode('utf-8', errors='ignore')
                            if more:
                                key += more
            finally:
                termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
            return key

        key = sys.stdin.readline().rstrip("\r\n")
        if not key:
            return "\x04"
        return key

    def _wait_for_console_input(self) -> List[Any]:
        key = self._read_console_key()

        if key in ("\x03", "\x04"):
            return [tcod.event.Quit()]

        event = self._console_key_to_event(key)
        return [event] if event else []

    def _get_perception_for_entity(self, entity: Entity) -> Optional[PerceptionStatus]:
        """Build a PerceptionStatus for an entity based on its surroundings."""
        if self.dungeon_map is None or self.fov is None:
            return None
        
        # Check if entity is visible to player
        visible = bool(self.fov[entity.x, entity.y]) if entity.x < self.fov.shape[0] and entity.y < self.fov.shape[1] else False
        
        # Find player distance
        player_dist = max(abs(entity.x - self.player.x), abs(entity.y - self.player.y))
        
        # Find visible threats and allies
        visible_threats = []
        visible_allies = []
        visible_items = []
        
        for e in self.entities:
            if e is entity or not e.is_alive:
                continue
            dist = max(abs(entity.x - e.x), abs(entity.y - e.y))
            if dist <= 8:  # Perception range
                if e is self.player:
                    visible_threats.append(e.id)
                elif e.is_commander:
                    visible_allies.append(e.id)
        
        return PerceptionStatus(
            entity_id=entity.id,
            can_see_player=visible,
            can_hear_player=player_dist <= 12,
            player_distance_estimate=float(player_dist),
            visible_threats=visible_threats,
            visible_allies=visible_allies,
            visible_items=visible_items,
            environment_danger=0.0,
            light_level=1.0,
        )
    
    def _process_llm_responses(self):
        """Process LLM responses from the response queue."""
        while not self.llm_response_queue.empty():
            try:
                result = self.llm_response_queue.get_nowait()
                entity_id = result.get('entity_id')
                for entity in self.entities:
                    if getattr(entity, 'id', None) == entity_id:
                        if result.get('success') and result.get('behavior_script'):
                            entity.behavior_script = result['behavior_script']
                        break
            except Exception:
                break
    
    def _fallback_monster_ai(self, entity: Entity):
        """Fallback AI for monsters when no behavior script is available."""
        if not entity.is_alive:
            return
        
        dist = max(abs(entity.x - self.player.x), abs(entity.y - self.player.y))
        if dist <= 15:
            entity.move_towards(self.player.x, self.player.y, self.dungeon_map, self.entities)
            if max(abs(entity.x - self.player.x), abs(entity.y - self.player.y)) <= 1:
                self.attack(entity, self.player)

    # -- barks: the garrison's command channel ---------------------------

    def _setup_bark_squads(self) -> None:
        """Give every commander the nearby mobs as a chain of command."""
        self.bark_channel = BarkChannel()
        if getattr(self, "bark_codex", None) is None:
            self.bark_codex = BarkCodex(language=self._player_language())
        leaders = [
            e for e in self.entities
            if e is not self.player
            and getattr(e, "is_commander", False)
            and not getattr(e, "is_final_challenge", False)
        ]
        for leader in leaders:
            members = [
                e.id for e in self.entities
                if e is not self.player and e is not leader
                and not getattr(e, "is_commander", False)
                and getattr(e, "item", None) is None
                and getattr(e, "is_alive", False)
                and abs(e.x - leader.x) <= 5 and abs(e.y - leader.y) <= 5
            ]
            if members:
                self.bark_channel.register_chain(leader.id, members)

    def _player_language(self) -> float:
        """0-10 language rating: (INT + CHA) / 5, the scale tongues are gated on."""
        stats = getattr(self.player, "stats", None) or {}
        try:
            return (int(stats.get("int", 10)) + int(stats.get("cha", 10))) / 5.0
        except (TypeError, ValueError):
            return 0.0

    def _bark_tongue(self) -> str:
        """The tongue this floor's garrison barks in."""
        theme = getattr(self.current_theme, "monster_theme", "") if self.current_theme else ""
        return tongue_for_theme(theme)

    def _entity_by_id(self, entity_id: Optional[str]):
        if not entity_id:
            return None
        for entity in self.entities:
            if getattr(entity, "id", None) == entity_id:
                return entity
        return None

    def _entity_sees_player(self, entity) -> bool:
        """Whether an entity has the player in sight (range, then walls)."""
        if entity is None or self.player is None:
            return False
        distance = max(abs(entity.x - self.player.x), abs(entity.y - self.player.y))
        if distance > self.bark_channel.earshot:
            return False
        return line_clear(entity.x, entity.y, self.player.x, self.player.y, self.dungeon_map)

    def _player_sees(self, entity) -> bool:
        """Whether the player can watch this entity right now."""
        if entity is None or self.fov is None or self.player is None:
            return False
        distance = max(abs(entity.x - self.player.x), abs(entity.y - self.player.y))
        if distance > self.bark_channel.earshot:
            return False
        try:
            return bool(self.fov[entity.x, entity.y])
        except (IndexError, TypeError, ValueError):
            return False

    def _leader_bark(self, leader, tongue: str) -> Optional[Bark]:
        """The order this leader barks this turn, if anything changed."""
        previous = self.bark_channel.last_order_of(leader.id)
        if self._entity_sees_player(leader):
            distance = max(abs(leader.x - self.player.x), abs(leader.y - self.player.y))
            if leader.hp * 2 < leader.max_hp:
                bark = Bark(leader.id, "ul", tongue, target_position=leader.home_position)
            elif distance <= 1:
                bark = Bark(leader.id, "tu", tongue, target_id=self.player.id,
                            target_position=(self.player.x, self.player.y))
            elif distance <= 6:
                bark = Bark(leader.id, "ka", tongue, target_id=self.player.id,
                            target_position=(self.player.x, self.player.y))
            else:
                return None
        else:
            fact = self.bark_channel.fact_for(leader.id)
            if fact is None or fact.target_position is None:
                return None
            bark = Bark(leader.id, "ka", tongue, target_position=fact.target_position)
        if previous is not None and previous.action == bark.action:
            return None  # orders hold until replaced; a quiet leader is not a bug
        return bark

    def _run_barks(self) -> None:
        """Issue this turn's orders and reports, and let the player hear them."""
        channel = getattr(self, "bark_channel", None)
        if channel is None or self.player is None:
            return
        channel.tick()
        channel.prune(
            entity.id for entity in self.entities if getattr(entity, "is_alive", False)
        )
        tongue = self._bark_tongue()
        for leader_id in channel.leader_ids():
            leader = self._entity_by_id(leader_id)
            if leader is None or not getattr(leader, "is_alive", False):
                continue
            bark = self._leader_bark(leader, tongue)
            if bark is not None:
                listeners = channel.route(bark, self.entities, self.dungeon_map)
                applied = channel.issue_order(bark, listeners)
                watched = any(self._player_sees(self._entity_by_id(sid)) for sid in applied)
                self._log_bark(bark, watched)
            # One scout reports contact up the chain while the leader is blind.
            if channel.fact_for(leader_id) is not None or self._entity_sees_player(leader):
                continue
            for member_id in channel.squad_of(leader_id):
                member = self._entity_by_id(member_id)
                if member is None or not self._entity_sees_player(member):
                    continue
                contact = Bark(member.id, "tik", tongue,
                               target_id=self.player.id,
                               target_position=(self.player.x, self.player.y))
                if channel.report(contact, leader_id, speaker_can_see=True):
                    self._log_bark(contact, self._player_sees(member))
                break

    def _log_bark(self, bark: Bark, observed: bool) -> None:
        """Render a bark the player can hear, and count earned observations."""
        speaker = self._entity_by_id(bark.speaker_id)
        channel = getattr(self, "bark_channel", None)
        codex = getattr(self, "bark_codex", None)
        if speaker is None or channel is None or codex is None:
            return
        if not channel.in_earshot(speaker, self.player, self.dungeon_map):
            return
        rendered = codex.render(bark)
        codex.hear(bark, bark.action if observed else None)
        self.add_message(f"{speaker.name} barks: {rendered}.")
        for line in codex.pop_announcements():
            self.add_message(line)

    def _take_bark_turn(self, actor) -> bool:
        """Give a squad order priority over the actor's own AI."""
        channel = getattr(self, "bark_channel", None)
        if channel is None or actor is self.player:
            return False
        bark = channel.order_for(getattr(actor, "id", ""))
        if bark is None:
            return False
        if not self._obey_order(actor, bark):
            return False
        actor.last_bark_token = bark.token
        actor.last_bark_action = bark.action
        return True

    def _obey_order(self, actor, bark: Bark) -> bool:
        """Execute one order; False only for an action the vocabulary lacks."""
        action = bark.action
        if action in ("advance", "take"):
            target = self._entity_by_id(bark.target_id) if bark.target_id else None
            target = target or self.player
            if self._adjacent(actor, target):
                self.attack(actor, target)
            else:
                self._advance_toward(actor, target.x, target.y)
            return True
        if action == "hold":
            if self._adjacent(actor, self.player):
                self.attack(actor, self.player)
            return True
        if action in ("flank_left", "flank_right"):
            side = 1 if action == "flank_right" else -1
            goal = self._flank_goal(self.player, side)
            if goal is not None:
                self._advance_toward(actor, goal[0], goal[1])
            if self._adjacent(actor, self.player):
                self.attack(actor, self.player)
            return True
        if action == "regroup":
            leader = self._entity_by_id(bark.speaker_id)
            if leader is not None and not self._adjacent(actor, leader):
                self._advance_toward(actor, leader.x, leader.y)
            return True
        if action == "withdraw":
            goal = bark.target_position or getattr(actor, "home_position", None)
            if goal:
                self._advance_toward(actor, goal[0], goal[1])
            return True
        return False

    def _advance_toward(self, actor, target_x: int, target_y: int) -> bool:
        """Step toward a tile, sidestepping a body in the way (a squad queues up)."""
        before = (actor.x, actor.y)
        actor.move_towards(target_x, target_y, self.dungeon_map, self.entities)
        if (actor.x, actor.y) != before:
            return True
        dx = max(-1, min(1, target_x - actor.x))
        dy = max(-1, min(1, target_y - actor.y))
        if abs(target_x - actor.x) >= abs(target_y - actor.y):
            sidesteps = [(0, 1), (0, -1)]
        else:
            sidesteps = [(1, 0), (-1, 0)]
        return any(
            actor.move_to(actor.x + ox, actor.y + oy, self.dungeon_map, self.entities)
            for ox, oy in sidesteps
        )

    def _flank_goal(self, target, side: int):
        """A walkable tile two squares to one side of the target."""
        for goal in ((target.x + side * 2, target.y), (target.x, target.y + side * 2)):
            try:
                if not bool(self.dungeon_map[goal[0], goal[1]]):
                    return goal
            except (IndexError, TypeError, ValueError):
                continue
        return None

    def _adjacent(self, actor, target) -> bool:
        return max(abs(actor.x - target.x), abs(actor.y - target.y)) <= 1

    def monster_turn(self, entity: Entity):
        if not entity.is_alive:
            return
        
        # Check for behavior script first
        if hasattr(entity, 'behavior_script') and entity.behavior_script:
            perception = self._get_perception_for_entity(entity)
            entity_state = {'health_pct': entity.hp / entity.max_hp if entity.max_hp > 0 else 1.0, 'in_combat': True}
            action = BehaviorScriptService().evaluate_script(entity.behavior_script, perception, entity_state)
            if action:
                self._execute_entity_action(entity, action)
                return
        
        # Fallback to default AI
        self._fallback_monster_ai(entity)
    
    def _execute_entity_action(self, entity: Entity, action):
        """Execute an action from a behavior script."""
        if not action:
            return
        
        action_type = action.action_type if hasattr(action, 'action_type') else str(action)
        
        if action_type == 'attack':
            self.attack(entity, self.player)
        elif action_type == 'flee':
            # Move away from player
            dx = entity.x - self.player.x
            dy = entity.y - self.player.y
            entity.move_to(entity.x + dx, entity.y + dy, self.dungeon_map, self.entities)
        elif action_type == 'patrol':
            # Simple patrol - move randomly
            entity.move_towards(self.player.x, self.player.y, self.dungeon_map, self.entities)
        elif action_type == 'wait':
            pass  # Do nothing
        elif action_type == 'search':
            # Move toward player's last known position
            if self.player:
                entity.move_towards(self.player.x, self.player.y, self.dungeon_map, self.entities)
        else:
            # Unknown action, use fallback
            self._fallback_monster_ai(entity)
    
    def attack(self, attacker: Entity, defender: Entity):
        event = CombatResolver.resolve_attack(attacker, defender)
        self.combat_log.add_event(event)
        self.combat_damage_log.record_event(event, attacker, defender)
        
        # Determine perspective for message routing
        if attacker is self.player:
            perspective = "attacker_is_player"
        elif defender is self.player:
            perspective = "defender_is_player"
        else:
            perspective = "neutral"
        
        # Route to categorized combat message system
        self.add_combat_message(event, attacker, defender, perspective)
        
        # Also add to general message_log for backward compatibility
        self.add_message(str(event))
        
        if event.result in (HitResult.HIT, HitResult.CRITICAL):
            defender.hp -= event.damage
            if defender is self.player:
                self._note_player_damage(event.damage)
            if defender.hp <= 0:
                defender.hp = 0
                if defender is self.player:
                    self.state.on_death(f"Killed by {attacker.name} at depth {self.state.depth}")
                self.on_kill(attacker, defender)
    
    def add_combat_message(self, event: CombatEvent, attacker: Entity, defender: Entity, perspective: str):
        """
        Route a combat event to the appropriate categorized message line.
        
        Args:
            event: The CombatEvent that occurred
            attacker: The attacking Entity
            defender: The defending Entity
            perspective: One of "attacker_is_player", "defender_is_player", "neutral"
        """
        # Initialize combat_message_log if it doesn't exist
        if not hasattr(self, "combat_message_log"):
            self.combat_message_log = {
                "player_actions": [],
                "against_player": [],
                "observable": [],
            }
        
        # Generate the perspective-aware message
        msg = event.__str__(perspective)
        
        if attacker is self.player:
            # Player is attacking — goes to "player_actions" line
            self.combat_message_log["player_actions"].append(msg)
        elif defender is self.player:
            # Player is being attacked — goes to "against_player" line
            self.combat_message_log["against_player"].append(msg)
        else:
            # Neither is player — only show if attacker is visible in FOV
            if self.fov is not None:
                if (0 <= attacker.x < self.fov.shape[0] and
                    0 <= attacker.y < self.fov.shape[1]):
                    if bool(self.fov[attacker.x, attacker.y]):
                        self.combat_message_log["observable"].append(msg)
        
        # Trim to max 20 entries per category
        for key in self.combat_message_log:
            if len(self.combat_message_log[key]) > 20:
                self.combat_message_log[key] = self.combat_message_log[key][-20:]
    
    def on_kill(self, killer: Entity, victim: Entity):
        self.add_message(f"{victim.name} is slain!")
        # Make the victim non-blocking so player can move into the space
        victim.blocks = False
        if killer is self.player:
            self.state.kills += 1
            context = getattr(self, "dm_context", None)
            if context is not None:
                context["current_level_kills"] = context.get("current_level_kills", 0) + 1
            # XP gain
            xp_gain = victim.max_hp + victim.power * 2
            self.player.xp += xp_gain
            self.add_message(f"Gained {xp_gain} XP.")
            
            # Loot
            if hasattr(victim, 'template') and victim.template.loot_table:
                for loot in victim.template.loot_table:
                    if random.random() < loot.get('probability', 0.5):
                        item = self.create_item_by_id(loot.get('item_id', ''))
                        if item:
                            self.drop_item(item, victim.x, victim.y)
    
    def check_level_up(self):
        while self.player.xp >= self.player.xp_to_next:
            self.player.xp -= self.player.xp_to_next
            self.player.level += 1
            self.player.xp_to_next = int(self.player.xp_to_next * 1.5)
            self.player.skill_points += 1
            # Monster DV rises with depth while power was frozen at its starting
            # value, so hit chance fell away floor by floor. Grow the attack
            # stat that DV is compared against (see depth_scaling.PLAYER_POWER_PER_DEPTH).
            self.player.power += 2
            self.player.max_hp += self.config['classes'][self.state.player_class]['hp_per_level']
            self.player.hp = self.player.max_hp
            self.add_message(f"Level up! You are now level {self.player.level}!")
    
    def pickup_item(self):
        # Read a clue note standing underfoot before treating the tile as loot.
        for entity in list(self.entities):
            if (entity is not self.player and getattr(entity, 'is_clue', False)
                    and entity.x == self.player.x and entity.y == self.player.y):
                self.add_message(f"You read: {getattr(entity, 'note_text', '')}")
                self.entities.remove(entity)
                self.energy_system.remove_entity(entity)
                return True
        for entity in list(self.entities):
            if (entity is not self.player and getattr(entity, 'is_stone', False)
                    and entity.x == self.player.x and entity.y == self.player.y):
                self._claim_stone(entity)
                return True
        for entity in self.entities:
            if entity is not self.player and hasattr(entity, 'item') and entity.item is not None and entity.x == self.player.x and entity.y == self.player.y:
                if self.player.inventory.add_item(entity.item):
                    self.add_message(f"Picked up {entity.item.name}.")
                    self.entities.remove(entity)
                    self.energy_system.remove_entity(entity)
                    return True
                else:
                    self.add_message("Inventory full!")
                    return False
        self.add_message("There is nothing here to pick up.")
        return False

    def drop_item(self, item: Item, x: int, y: int):
        entity = Entity(x=x, y=y, char=item.symbol, color=COLORS['item'], name=item.name, blocks=False, hp=1, max_hp=1)
        entity.item = item
        self.entities.append(entity)
    
    def use_stairs_down(self):
        if self.stair_down_pos and self.player.x == self.stair_down_pos[0] and self.player.y == self.stair_down_pos[1]:
            self.generate_level(self.state.depth + 1, self.state.branch)
            self.add_message("You descend deeper into the dungeon...")
    
    def use_stairs_up(self):
        if self.stair_up_pos and self.player.x == self.stair_up_pos[0] and self.player.y == self.stair_up_pos[1]:
            if self.state.depth > 1:
                self.generate_level(self.state.depth - 1, self.state.branch)
                self.add_message("You climb back up...")
            else:
                # Walking out of the entrance is not a win: the goal is the
                # Warden at the bottom. Leaving records an unfinished run.
                self.add_message(
                    "You climb back to the surface. The dungeon is unfinished — "
                    f"{self.objective_text()}"
                )
                self.running = False
    
    def show_inventory(self):
        self.showing_inventory = True
        self.inventory_selection = 0
        while self.showing_inventory:
            self.render_inventory()
            for event in self._wait_for_events():
                if isinstance(event, tcod.event.KeyDown):
                    if event.sym in (tcod.event.KeySym.ESCAPE, tcod.event.KeySym.I):
                        self.showing_inventory = False
                        break  # break out of event loop after closing inventory
                    elif event.sym == tcod.event.KeySym.UP:
                        if self.player and self.player.inventory:
                            item_count = len(self.player.inventory.items)
                            if item_count > 0:
                                self.inventory_selection = (self.inventory_selection - 1) % item_count
                    elif event.sym == tcod.event.KeySym.DOWN:
                        if self.player and self.player.inventory:
                            item_count = len(self.player.inventory.items)
                            if item_count > 0:
                                self.inventory_selection = (self.inventory_selection + 1) % item_count
                    elif event.sym in (tcod.event.KeySym.RETURN, tcod.event.KeySym.KP_ENTER):
                        if self.player and self.player.inventory:
                            item = self.player.inventory.get_item(self.inventory_selection)
                            if item:
                                if item.equipped:
                                    self.player.inventory.unequip(item.id)
                                else:
                                    slots = self.player.inventory._get_valid_slots_for_item(item)
                                    if slots:
                                        self.player.inventory.equip(item.id, slots[0])
                    
                    elif event.sym == tcod.event.KeySym.D:
                        # Drop selected item
                        if self.player and self.player.inventory:
                            item = self.player.inventory.get_item(self.inventory_selection)
                            if item:
                                if item.equipped:
                                    self.add_message("Unequip the item before dropping it.")
                                else:
                                    # Remove from inventory and place on ground
                                    self.player.inventory.remove_item(item.id)
                                    self.drop_item(item, self.player.x, self.player.y)
                                    self.add_message(f"Dropped {item.name}.")
                                    # Adjust selection if needed
                                    item_count = len(self.player.inventory.items)
                                    if item_count > 0 and self.inventory_selection >= item_count:
                                        self.inventory_selection = item_count - 1
                    
                    elif event.sym == tcod.event.KeySym.U:
                        # Use/Equip selected item
                        if self.player and self.player.inventory:
                            item = self.player.inventory.get_item(self.inventory_selection)
                            if item:
                                if item.item_type in (ItemType.POTION, ItemType.SCROLL, ItemType.FOOD, ItemType.WAND):
                                    # Use consumable
                                    result = self.player.use_item(item)
                                    if result:
                                        self.add_message(f"Used {item.name}.")
                                        # Adjust selection if needed
                                        item_count = len(self.player.inventory.items)
                                        if item_count > 0 and self.inventory_selection >= item_count:
                                            self.inventory_selection = item_count - 1
                                    else:
                                        self.add_message(f"Cannot use {item.name}.")
                                elif item.item_type in (ItemType.WEAPON, ItemType.ARMOR, ItemType.ACCESSORY):
                                    # Equip/unequip equipment
                                    if item.equipped:
                                        self.player.inventory.unequip(item.id)
                                        self.add_message(f"Unequipped {item.name}.")
                                    else:
                                        slots = self.player.inventory._get_valid_slots_for_item(item)
                                        if slots:
                                            self.player.inventory.equip(item.id, slots[0])
                                            self.add_message(f"Equipped {item.name}.")
                                        else:
                                            self.add_message(f"Cannot equip {item.name}.")
                                else:
                                    self.add_message(f"{item.name} is not usable.")
    
    def show_character(self):
        self.showing_character = True
        while self.showing_character:
            self.render_character()
            for event in self._wait_for_events():
                if isinstance(event, tcod.event.KeyDown):
                    if event.sym in (tcod.event.KeySym.ESCAPE, tcod.event.KeySym.C):
                        self.showing_character = False
                    elif event.sym in (tcod.event.KeySym.UP, tcod.event.KeySym.DOWN,
                                        tcod.event.KeySym.LEFT, tcod.event.KeySym.RIGHT,
                                        tcod.event.KeySym.W, tcod.event.KeySym.S,
                                        tcod.event.KeySym.A, tcod.event.KeySym.D):
                        pass  # Arrow/WASD reserved for future character sheet navigation
    
    def show_menu(self):
        self.showing_menu = True
        self.menu_selection = 0
        menu_options = ["Resume", "Save & Quit", "Load saved run", "Quit (No Save)"]
        
        while self.showing_menu:
            self.render_menu(menu_options)
            for event in self._wait_for_events():
                if isinstance(event, tcod.event.KeyDown):
                    if event.sym == tcod.event.KeySym.ESCAPE:
                        self.showing_menu = False
                    elif event.sym == tcod.event.KeySym.UP:
                        self.menu_selection = (self.menu_selection - 1) % len(menu_options)
                    elif event.sym == tcod.event.KeySym.DOWN:
                        self.menu_selection = (self.menu_selection + 1) % len(menu_options)
                    elif event.sym in (tcod.event.KeySym.RETURN, tcod.event.KeySym.KP_ENTER):
                        if self.menu_selection == 0:
                            self.showing_menu = False
                        elif self.menu_selection == 1:
                            self.save_and_quit()
                        elif self.menu_selection == 2:
                            if self.load_last_save():
                                self.showing_menu = False
                        elif self.menu_selection == 3:
                            self.quit_no_save()
    
    def save_and_quit(self):
        self.save_system.save(
            self.state, self.player, self.dungeon_map, self.entities,
            self.energy_system, dm_context=self.dm_context,
            explored=self.explored, theme=self.current_theme,
        )
        if self.config['gameplay'].get('score_on_quit', True):
            self.highscores.add(self.state)
        self.add_message("Game saved.")
        self.running = False
        self.showing_menu = False

    def load_last_save(self) -> bool:
        """Resume the most recently written run, if there is one."""
        run_id = self.save_system.latest_run_id()
        if not run_id:
            self.add_message("No saved run found.")
            return False
        return self.load_game(run_id)

    def load_game(self, run_id: str) -> bool:
        """Restore a saved run, floor scorecard included."""
        data = self.save_system.load(run_id)
        if data is None:
            self.add_message(f"No save found for run {run_id}.")
            return False
        try:
            self._apply_save(data)
        except Exception as exc:  # a broken save must not crash the run
            self.add_message(f"Could not load save: {exc}")
            return False
        self.add_message(
            f"Resumed {self.state.player_name} at depth {self.state.depth}."
        )
        return True

    def _apply_save(self, data: Dict[str, Any]) -> None:
        """Replace the live run with the contents of a save file."""
        raw_state = data["state"]
        self.state = GameState(
            run_id=raw_state.get("run_id", "save"),
            seed=int(raw_state.get("seed", 0)),
            turn=int(raw_state.get("turn", 0)),
            depth=int(raw_state.get("depth", 1)),
            branch=raw_state.get("branch", "main"),
            kills=int(raw_state.get("kills", 0)),
            gold_found=int(raw_state.get("gold_found", 0)),
            items_identified=int(raw_state.get("items_identified", 0)),
            start_time=float(raw_state.get("start_time", 0.0)),
            death_cause=raw_state.get("death_cause"),
            player_name=raw_state.get("player_name", "Adventurer"),
            player_class=raw_state.get("player_class", "warrior"),
            flags=set(raw_state.get("flags") or []),
            stones_taken=int(raw_state.get("stones_taken", 0) or 0),
        )
        self.turn = self.state.turn
        self.player = self._restore_player(data.get("player") or {})
        self.dungeon_map = np.array(data["dungeon_map"], dtype=bool)
        self.entities = [self.player] + [
            self._restore_entity(raw) for raw in data.get("entities", [])
        ]
        self.current_theme = self._restore_theme(data.get("theme"))
        self._restore_energy(data.get("energy_system") or [])
        self.dm_context = self._restore_dm_context(data.get("dm_context"))
        if not self.dm_context["levels"] and not data.get("dm_context"):
            # Older saves have no scorecard: start one at the floor we resumed on.
            self._begin_floor_tracking()
        self._restore_explored(data.get("explored"))
        self._register_restored_agents()
        self.bark_codex = None
        self._final_challenge_entity = next(
            (e for e in self.entities if getattr(e, "is_final_challenge", False)),
            None,
        )
        self._final_defeated = FINAL_CHALLENGE.save_flag in self.state.flags
        self._setup_bark_squads()

    def _restore_dm_context(self, raw: Any) -> Dict[str, Any]:
        context = self._new_dm_context()
        if not isinstance(raw, dict):
            return context
        levels = []
        for entry in raw.get("levels", [])[-10:]:
            try:
                levels.append(FloorRecord.from_dict(entry).to_dict())
            except (TypeError, ValueError):
                continue
        context["levels"] = levels
        for key in (
            "current_level_kills", "current_level_damage_taken",
            "current_level_close_calls", "current_level_start_turn",
            "current_level_start_hp", "current_level_max_hp",
            "total_level_monsters",
        ):
            value = raw.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                context[key] = int(value)
        return context

    def _restore_theme(self, raw: Any):
        if not isinstance(raw, dict):
            return None
        from src.domain.entities.core_entities import LevelTheme
        known = set(LevelTheme.__dataclass_fields__)
        return LevelTheme(**{key: raw[key] for key in raw if key in known})

    def _restore_item(self, raw: Dict[str, Any]):
        from src.domain.entities.core_entities import Item
        from src.domain.value_objects.core_types import EquipmentSlot, ItemType
        try:
            item_type = ItemType(raw.get("item_type", "misc"))
        except ValueError:
            item_type = ItemType.MISC
        slot = None
        if raw.get("equipped_slot"):
            try:
                slot = EquipmentSlot(raw["equipped_slot"])
            except ValueError:
                slot = None
        return Item(
            id=raw.get("id", ""), name=raw.get("name", "Unknown"),
            item_type=item_type, symbol=raw.get("symbol", "?"),
            weight=int(raw.get("weight", 1)), value=int(raw.get("value", 0)),
            damage_bonus=int(raw.get("damage_bonus", 0)),
            defense_bonus=int(raw.get("defense_bonus", 0)),
            to_hit_bonus=int(raw.get("to_hit_bonus", 0)),
            encumbrance=int(raw.get("encumbrance", 0)),
            special_effect=raw.get("special_effect"),
            effect_strength=int(raw.get("effect_strength", 0)),
            description=raw.get("description", ""),
            equipped=bool(raw.get("equipped", False)),
            equipped_slot=slot,
            identified=bool(raw.get("identified", False)),
            appearance=raw.get("appearance", ""),
            effects=dict(raw.get("effects") or {}),
            dc=int(raw.get("dc", 0)), kd=int(raw.get("kd", 0)),
            sd=int(raw.get("sd", 0)), ed=int(raw.get("ed", 0)),
            required_skill=raw.get("required_skill"),
        )

    def _restore_inventory(self, raw: Dict[str, Any]) -> Inventory:
        from src.domain.value_objects.core_types import EquipmentSlot
        inventory = Inventory(max_weight=int(raw.get("max_weight", 100)))
        inventory.items = [
            self._restore_item(item) for item in raw.get("items", [])
        ]
        for slot_name, item_raw in (raw.get("equipment") or {}).items():
            if not item_raw:
                continue
            try:
                slot = EquipmentSlot(slot_name)
            except ValueError:
                continue
            item = next(
                (i for i in inventory.items if i.id == item_raw.get("id")), None)
            if item is None:
                item = self._restore_item(item_raw)
                inventory.items.append(item)
            item.equipped = True
            item.equipped_slot = slot
            inventory.equipment[slot] = item
        return inventory

    def _restore_player(self, raw: Dict[str, Any]) -> Entity:
        kwargs = dict(
            x=int(raw.get("x", 0)), y=int(raw.get("y", 0)),
            char=raw.get("char", "@"),
            color=tuple(raw.get("color") or (255, 255, 255)),
            name=raw.get("name", "Adventurer"),
            blocks=bool(raw.get("blocks", True)),
            hp=int(raw.get("hp", 10)), max_hp=int(raw.get("max_hp", 10)),
            power=int(raw.get("power", 5)), defense=int(raw.get("defense", 2)),
            speed=int(raw.get("speed", 100)),
            intel_tier=int(raw.get("intel_tier", 3)),
            is_commander=bool(raw.get("is_commander", False)),
            home_position=tuple(raw.get("home_position") or (0, 0)),
            inventory=self._restore_inventory(raw.get("inventory") or {}),
            stats=dict(raw.get("stats") or {
                "str": 10, "dex": 10, "con": 10,
                "int": 10, "wis": 10, "cha": 10,
            }),
            level=int(raw.get("level", 1)),
            xp=int(raw.get("xp", 0)),
            xp_to_next=int(raw.get("xp_to_next", 100)),
            skill_points=int(raw.get("skill_points", 0)),
            known_skills=list(raw.get("known_skills") or []),
            nutrition=int(raw.get("nutrition", 1000)),
            max_nutrition=int(raw.get("max_nutrition", 2000)),
            gold=int(raw.get("gold", 0)),
            kill_count=int(raw.get("kill_count", 0)),
            identified_types=set(raw.get("identified_types") or []),
            flags=set(raw.get("flags") or []),
            effects=dict(raw.get("effects") or {}),
        )
        if raw.get("id"):
            kwargs["id"] = raw["id"]
        player = Entity(**kwargs)
        if raw.get("characteristics"):
            from src.domain.value_objects.fuzion_stats import (
                PrimaryCharacteristics, DerivedCharacteristics, SkillSet,
            )
            player.characteristics = PrimaryCharacteristics.from_dict(
                raw["characteristics"])
            derived = raw.get("derived") or {}
            if derived:
                player.derived = DerivedCharacteristics(**{
                    key: int(value) for key, value in derived.items()
                    if key in DerivedCharacteristics.__dataclass_fields__
                })
            else:
                player.derived = DerivedCharacteristics.from_primary(
                    player.characteristics)
            if raw.get("skill_set"):
                player.skill_set = SkillSet(**{
                    key: float(value) for key, value in raw["skill_set"].items()
                    if key in SkillSet.__dataclass_fields__
                })
        return player

    def _restore_entity(self, raw: Dict[str, Any]) -> Entity:
        kwargs = dict(
            x=int(raw.get("x", 0)), y=int(raw.get("y", 0)),
            char=raw.get("char", "?"),
            color=tuple(raw.get("color") or (255, 255, 255)),
            name=raw.get("name", "Unknown"),
            blocks=bool(raw.get("blocks", True)),
            hp=int(raw.get("hp", 0)), max_hp=int(raw.get("max_hp", 0)),
            power=int(raw.get("power", 0)), defense=int(raw.get("defense", 0)),
            speed=int(raw.get("speed", 100)),
            intel_tier=int(raw.get("intel_tier", 0)),
            is_commander=bool(raw.get("is_commander", False)),
            home_position=tuple(raw.get("home_position") or (0, 0)),
            effects=dict(raw.get("effects") or {}),
        )
        if raw.get("id"):
            kwargs["id"] = raw["id"]
        entity = Entity(**kwargs)
        item_raw = raw.get("item")
        if item_raw:
            entity.item = self._restore_item(item_raw)
        if raw.get("is_clue"):
            entity.is_clue = True
            entity.note_text = raw.get("note_text", "")
        if raw.get("is_final_challenge"):
            entity.is_final_challenge = True
        if raw.get("is_stone"):
            entity.is_stone = True
            entity.stone_depth = int(raw.get("stone_depth", 0) or 0)
        return entity

    def _restore_energy(self, entries: List[Dict[str, Any]]) -> None:
        self.energy_system = EnergySystem()
        by_id = {getattr(entity, "id", None): entity for entity in self.entities}
        for entry in entries:
            target = by_id.get(entry.get("id"))
            raw_entity = entry.get("entity")
            if target is None and isinstance(raw_entity, dict):
                # Saves written before the compact energy format stored a copy.
                target = next((
                    entity for entity in self.entities
                    if entity.name == raw_entity.get("name")
                    and entity.x == raw_entity.get("x")
                    and entity.y == raw_entity.get("y")
                ), None)
            if target is not None:
                self.energy_system.add_entity(
                    target, initial_energy=int(entry.get("energy", 0)))

    def _restore_explored(self, raw: Any) -> None:
        explored = None
        if isinstance(raw, list):
            candidate = np.array(raw, dtype=bool)
            if candidate.shape == self.dungeon_map.shape:
                explored = candidate
        self.fov_system.explored = explored
        self.fov = self.fov_system.compute(
            self.dungeon_map, self.player.x, self.player.y)
        self.explored = self.fov_system.explored.copy()

    def _register_restored_agents(self) -> None:
        self.agent_manager = AgentManager()
        for entity in self.entities:
            if entity is self.player or getattr(entity, "item", None) is not None:
                continue
            if getattr(entity, "is_commander", False):
                agent = CommanderAgent(entity, home_position=(entity.x, entity.y))
            else:
                agent = RandomAgent(entity, agent_type=AgentType.MONSTER)
            self.agent_manager.register_agent(agent)
    
    def quit_no_save(self):
        self.running = False
        self.showing_menu = False
    
    def game_over(self):
        if self.dm_enabled:
            self.dm_agent.record_run_outcome("died")
        self.add_message(self.story.death_text)
        if self.state.death_cause is None:
            if self.player is not None and self.player.nutrition <= 0:
                self.state.on_death("Starvation")
            else:
                self.state.on_death("Unknown")
        self.highscores.add(self.state)
        self.save_system.delete(self.state.run_id)
        self.render()
        time.sleep(3)
        self.running = False

    def victory(self):
        if self.dm_enabled:
            self.dm_agent.record_run_outcome("escaped")
        self.add_message(self.story.victory_text)
        self.state.on_death("Victory")
        self.highscores.add(self.state)
        self.save_system.delete(self.state.run_id)
        self.render()
        time.sleep(3)
        self.running = False
    
    def render(self):
        self.renderer.clear()
        self.ui.render_dungeon(self.dungeon_map, self.fov, self.explored, self.player)
        self.ui.render_entities(self.entities, self.fov, self.player)
        self.ui.render_ui(self.player, self.state, self.combat_log, self.turn, self)
        
        self.renderer.present()
    
    def render_inventory(self):
        """Render the inventory screen with left panel (list) and right panel (description)."""
        self.renderer.clear()
        
        inv = self.player.inventory if self.player and self.player.inventory else None
        
        # Panel positions
        left_x = 2
        desc_x = 60
        panel_width = 55
        
        # Header
        if inv:
            header = f"═ INVENTORY (Weight: {inv.get_total_weight()}/{inv.max_weight}) ═"
        else:
            header = "═ INVENTORY ═"
        self.renderer.print(left_x, 2, header, COLORS['text'])
        
        lines_y = 4
        
        # Equipped section
        self.renderer.print(left_x, lines_y, "▼ EQUIPPED:", COLORS['gold'])
        lines_y += 1
        
        if inv:
            for slot in EquipmentSlot:
                item = inv.equipment.get(slot) if inv.equipment else None
                if item:
                    emoji = get_item_emoji(item.item_type.value, item.name)
                    line = f"  {emoji} {slot.value:12} : {item.display_name(self.player.identified_types)}"
                else:
                    line = f"  {'  '} {slot.value:12} : [empty]"
                self.renderer.print(left_x, lines_y, line, COLORS['text'])
                lines_y += 1
        
        lines_y += 1
        self.renderer.print(left_x, lines_y, "▼ BACKPACK:", COLORS['gold'])
        lines_y += 1
        
        if inv and inv.items:
            for idx, item in enumerate(inv.items):
                status = " (E)" if item.equipped else ""
                prefix = "▶ " if idx == self.inventory_selection else "  "
                emoji = get_item_emoji(item.item_type.value, item.name)
                line = f"{prefix}{emoji} {item.display_name(self.player.identified_types)}{status}"
                color = COLORS['gold'] if idx == self.inventory_selection else COLORS['text']
                self.renderer.print(left_x, lines_y, line, color)
                lines_y += 1
        else:
            self.renderer.print(left_x, lines_y, "  (empty)", COLORS['text_dim'])
            lines_y += 1
        
        # Right panel: description for selected item
        if inv:
            item = inv.get_item(self.inventory_selection)
            if item:
                self._render_item_description(desc_x, 4, panel_width, item)
        
        # Footer controls
        controls_y = 48
        self.renderer.print(left_x, controls_y, "[ENTER] Equip/Unequip  [U] Use  [D] Drop  [ESC/I] Close", COLORS['text_dim'])
        
        self.renderer.present()
    
    def _safe_int(self, value) -> int:
        """
        Safely convert a value to int, handling None, int, and string values.
        
        For strings, extracts the first numeric value found (e.g., '1d8 + 4 slashing' -> 1).
        Returns 0 for None, empty strings, or strings with no numbers.
        
        Args:
            value: Value to convert (None, int, or str)
            
        Returns:
            Integer value or 0 if conversion not possible
        """
        if value is None:
            return 0
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            if not value.strip():
                return 0
            # Extract first number from string (handles dice notation like '1d8 + 4 slashing')
            import re
            match = re.search(r'\d+', value)
            if match:
                return int(match.group())
            return 0
        # Fallback for other types
        try:
            return int(value)
        except (ValueError, TypeError):
            return 0

    def _render_item_description(self, x: int, y: int, width: int, item) -> None:
        """
        Render the item description panel at position (x, y) with given width.
        
        Args:
            x: Left column of panel (e.g., 60)
            y: Top row of panel (e.g., 4)
            width: Panel width in characters (e.g., 55)
            item: Item object to describe
        """
        # Box-drawing characters
        TL = "┌"
        TR = "┐"
        BL = "└"
        BR = "┘"
        H = "─"
        V = "│"
        T_DOWN = "┬"
        T_UP = "┴"
        T_RIGHT = "├"
        T_LEFT = "┤"
        
        # Colors
        border_color = COLORS['text_dim']
        title_color = COLORS['gold']
        label_color = COLORS['text']
        value_color = COLORS['text']
        desc_color = COLORS['text_dim']
        tag_color = COLORS['text']
        magic_color = COLORS['magic']
        
        # 1. Top border
        self.renderer.print(x, y, TL + H * (width - 2) + TR, border_color)
        
        # 2. Item name (truncated to fit)
        name = item.display_name(self.player.identified_types if self.player else set())
        name_display = name[:width - 4]  # Leave space for borders and padding
        self.renderer.print(x, y + 1, f"{V} {name_display:<{width-4}} {V}", title_color)
        
        # 3. Separator
        self.renderer.print(x, y + 2, T_RIGHT + H * (width - 2) + T_LEFT, border_color)
        
        # 4. Stats section
        row = y + 3
        
        # Type
        item_type_str = item.item_type.value if hasattr(item.item_type, 'value') else str(item.item_type)
        self.renderer.print(x, row, f"{V} Type: {item_type_str:<{width-10}} {V}", label_color)
        row += 1
        
        # Value
        self.renderer.print(x, row, f"{V} Value: {item.value} gold{' ' * (width - 15 - len(str(item.value)))} {V}", label_color)
        row += 1
        
        # Weight
        self.renderer.print(x, row, f"{V} Weight: {item.weight}{' ' * (width - 13 - len(str(item.weight)))} {V}", label_color)
        row += 1
        
        # Combat stats (only if any > 0)
        damage_bonus = self._safe_int(item.damage_bonus)
        to_hit_bonus = self._safe_int(item.to_hit_bonus)
        defense_bonus = self._safe_int(item.defense_bonus)
        
        if damage_bonus > 0 or to_hit_bonus > 0 or defense_bonus > 0:
            stat_parts = []
            if damage_bonus > 0:
                stat_parts.append(f"+{damage_bonus} DMG")
            if to_hit_bonus > 0:
                stat_parts.append(f"+{to_hit_bonus} HIT")
            if defense_bonus > 0:
                stat_parts.append(f"+{defense_bonus} DEF")
            stat_str = ", ".join(stat_parts)
            self.renderer.print(x, row, f"{V} Stats: {stat_str:<{width - 12}} {V}", label_color)
            row += 1
        
        # Effect
        if item.special_effect:
            effect_str = f"{item.special_effect}+{item.effect_strength}" if item.effect_strength > 0 else item.special_effect
            self.renderer.print(x, row, f"{V} Effect: {effect_str:<{width - 13}} {V}", magic_color)
            row += 1
        
        # 5. Description separator
        self.renderer.print(x, row, T_RIGHT + H * (width - 2) + T_LEFT, border_color)
        row += 1
        
        # 6. Description text (word-wrapped)
        desc = item.description or "No description available."
        words = desc.split()
        line = ""
        for word in words:
            if len(line) + len(word) + 1 > width - 6:  # -6 for borders and padding
                self.renderer.print(x, row, f"{V} {line:<{width-4}} {V}", desc_color)
                row += 1
                line = word
            else:
                line = f"{line} {word}".strip()
        if line:
            self.renderer.print(x, row, f"{V} {line:<{width-4}} {V}", desc_color)
            row += 1
        
        # 7. Tags
        tags = []
        if item.item_type.value in ("potion", "scroll", "food"):
            tags.append("Usable")
        if hasattr(item, 'consumable') and item.consumable:
            tags.append("Consumable")
        if item.item_type.value in ("weapon", "armor", "accessory"):
            tags.append("Equippable")
        if item.equipped:
            tags.append("Equipped")
        
        if tags:
            tag_str = "  ".join(f"[{t}]" for t in tags)
            self.renderer.print(x, row, f"{V} {tag_str:<{width-4}} {V}", tag_color)
            row += 1
        
        # 8. Bottom border
        self.renderer.print(x, row, BL + H * (width - 2) + BR, border_color)
    
    def render_character(self):
        self.renderer.clear()
        lines = [
            f"═ CHARACTER ═",
            f"Name: {self.player.name}",
            f"Class: {self.config['classes'][self.state.player_class]['name']}",
            f"Level: {self.player.level}  XP: {self.player.xp}/{self.player.xp_to_next}",
            f"HP: {self.player.hp}/{self.player.max_hp}",
            f"",
            f"Stats:",
            f"  STR: {self.player.stats['str']}  DEX: {self.player.stats['dex']}  CON: {self.player.stats['con']}",
            f"  INT: {self.player.stats['int']}  WIS: {self.player.stats['wis']}  CHA: {self.player.stats['cha']}",
            f"",
            f"Combat:",
            f"  Power: {self.player.power}  Defense: {self.player.defense}  AC: {self.player.armor_class}",
            f"  To-Hit: +{self.player.to_hit_bonus}  Damage: +{self.player.damage_bonus}",
            f"",
            f"Skills: {', '.join(self.player.known_skills) if self.player.known_skills else 'None'}",
            f"Skill Points: {self.player.skill_points}",
            f"",
            f"Gold: {self.player.gold}  Kills: {self.player.kill_count}",
            f"Nutrition: {self.player.nutrition}/{self.player.max_nutrition}",
        ]
        
        for i, line in enumerate(lines):
            self.renderer.print(2, 2 + i, line, COLORS['text'])
        
        # Present using the renderer
        self.renderer.present()
    
    def render_menu(self, options: List[str]):
        self.renderer.clear()
        self.renderer.print(self.screen_width // 2 - 10, self.screen_height // 2 - 3, "═ MENU ═", COLORS['gold'])
        for i, option in enumerate(options):
            color = COLORS['gold'] if i == self.menu_selection else COLORS['text']
            prefix = "> " if i == self.menu_selection else "  "
            self.renderer.print(self.screen_width // 2 - 10, self.screen_height // 2 - 1 + i, f"{prefix}{option}", color)
        
        # Only present if using graphical rendering
        self.renderer.present()
    
    def add_message(self, msg: str):
        self.message_log.append(msg)
        if len(self.message_log) > 100:
            self.message_log.pop(0)
        print(msg)
    
    def cleanup(self):
        # Export combat damage log
        if hasattr(self, 'combat_damage_log'):
            try:
                log_path = self.combat_damage_log.export_to_json(self.state.run_id)
                print(f"Combat damage log written to: {log_path}")
            except Exception as e:
                print(f"Warning: Could not export combat damage log: {e}")
        
        if self.ollama:
            self.ollama.stop()
        if self.context:
            self.context.__exit__(None, None, None)

    def _new_dm_context(self) -> Dict[str, Any]:
        """A fresh per-floor scorecard for the DM's read on the argument."""
        return {
            "levels": [],
            "current_level_kills": 0,
            "current_level_damage_taken": 0,
            "current_level_close_calls": 0,
            "current_level_start_turn": getattr(self, "turn", 0),
            "current_level_start_hp": getattr(getattr(self, "player", None), "hp", 0),
            "current_level_max_hp": getattr(getattr(self, "player", None), "max_hp", 0),
            "total_level_monsters": 0,
        }

    def _last_floor_context(self) -> str:
        """One line describing the floor just finished, or '' on the first floor."""
        context = getattr(self, "dm_context", None)
        if not context or not context.get("levels"):
            return ""
        try:
            return FloorRecord.from_dict(context["levels"][-1]).to_prompt_line()
        except (TypeError, ValueError):
            return ""

    def _begin_floor_tracking(self) -> None:
        """Reset the per-floor counters after a floor has been generated."""
        context = getattr(self, "dm_context", None)
        if context is None:
            return
        context["current_level_kills"] = 0
        context["current_level_damage_taken"] = 0
        context["current_level_close_calls"] = 0
        context["current_level_start_turn"] = getattr(self, "turn", 0)
        context["current_level_start_hp"] = getattr(getattr(self, "player", None), "hp", 0)
        context["current_level_max_hp"] = getattr(getattr(self, "player", None), "max_hp", 0)
        context["total_level_monsters"] = self._count_monsters()

    def _count_monsters(self) -> int:
        """Count spawned creatures, excluding the player, items and clues."""
        player = getattr(self, "player", None)
        count = 0
        for entity in getattr(self, "entities", []):
            if entity is player:
                continue
            if getattr(entity, "item", None) is not None:
                continue
            if getattr(entity, "is_clue", False):
                continue
            if getattr(entity, "max_hp", 0) <= 0:
                continue
            count += 1
        return count

    def _note_player_damage(self, damage: int) -> None:
        """Record damage taken and mark a close call at most once per floor."""
        context = getattr(self, "dm_context", None)
        if context is None:
            return
        damage = max(0, int(damage))
        context["current_level_damage_taken"] = (
            context.get("current_level_damage_taken", 0) + damage
        )
        max_hp = context.get("current_level_max_hp") or getattr(
            getattr(self, "player", None), "max_hp", 0)
        player = getattr(self, "player", None)
        if max_hp and player is not None and player.hp / max_hp <= 0.25:
            context["current_level_close_calls"] = 1

    def _record_level_performance(self) -> None:
        """Close the current floor into the DM's scorecard."""
        context = getattr(self, "dm_context", None)
        if context is None:
            return

        theme = getattr(self, "current_theme", None)
        record = FloorRecord(
            depth=getattr(self.state, "depth", 0),
            theme_name=getattr(theme, "name", "Unknown") or "Unknown",
            monster_theme=getattr(theme, "monster_theme", "unknown") or "unknown",
            monsters_killed=context.get("current_level_kills", 0),
            total_monsters=context.get("total_level_monsters", 0),
            turns_taken=max(0, getattr(self, "turn", 0) - context.get(
                "current_level_start_turn", getattr(self, "turn", 0))),
            damage_taken=context.get("current_level_damage_taken", 0),
            max_hp=context.get("current_level_max_hp", 0),
            close_calls=context.get("current_level_close_calls", 0),
            stones_taken=getattr(self.state, "stones_taken", 0),
        )

        context.setdefault("levels", []).append(record.to_dict())
        context["levels"] = context["levels"][-10:]
        self._begin_floor_tracking()
