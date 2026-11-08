"""Legacy commander prompt queue and LLM response plumbing."""

import json
import queue
import time
from typing import Dict, List, Optional, Tuple

import numpy as np

from src.domain.entities.core_entities import Entity
from src.infrastructure.external.embedded_ollama import EmbeddedOllama

def interpret_commander_action(commander: Entity, player: Entity, dungeon_map: np.ndarray, entities: List[Entity]) -> Tuple[str, Optional[Tuple[int, int]]]:
    if not commander.current_command:
        return "WAIT", None
    
    cmd = commander.current_command.get("command", "WAIT")
    
    if cmd == "ATTACK_PLAYER":
        return "ATTACK", (player.x, player.y)
    elif cmd == "DEFEND_COMMANDER":
        return "DEFEND", commander.home_position
    elif cmd == "RETREAT_TO_ROOM":
        return "RETREAT", commander.home_position
    elif cmd == "HOLD_POSITION":
        return "WAIT", None
    elif cmd == "FLANK_LEFT":
        return "FLANK", "LEFT"
    elif cmd == "FLANK_RIGHT":
        return "FLANK", "RIGHT"
    else:
        return "WAIT", None

def validate_llm_response(response: Dict) -> Dict:
    valid_commands = ["ATTACK_PLAYER", "DEFEND_COMMANDER", "RETREAT_TO_ROOM", "HOLD_POSITION", "FLANK_LEFT", "FLANK_RIGHT", "DEFAULT_ATTACK", "WAIT"]
    command = response.get("command", "DEFAULT_ATTACK")
    if command not in valid_commands:
        command = "ATTACK_PLAYER"
    shout = response.get("commander_shout", "CHAAAARGE!")
    return {"command": command, "commander_shout": shout}

llm_request_queue = queue.Queue()

llm_response_queue = queue.Queue()

llm_metrics = {"requests": 0, "responses": 0, "total_latency_ms": 0.0}

def local_llm_worker(ollama: EmbeddedOllama):
    while True:
        try:
            prompt_data = llm_request_queue.get()
            if prompt_data is None:
                break
            
            response = ollama.generate_json(
                prompt_data["prompt"],
                temperature=0.7,
                top_p=0.9,
                num_predict=512,
                timeout=10
            )
            
            if response:
                validated = validate_llm_response(response)
                llm_response_queue.put({
                    "commander_id": prompt_data["commander_id"],
                    "commander_shout": validated["commander_shout"],
                    "command": validated["command"],
                    "request_ts": prompt_data.get("ts", time.time()),
                    "response_ts": time.time()
                })
            else:
                llm_response_queue.put({
                    "commander_id": prompt_data["commander_id"],
                    "commander_shout": "The AI brain stumbles!",
                    "command": "DEFAULT_ATTACK",
                    "request_ts": prompt_data.get("ts", time.time()),
                    "response_ts": time.time()
                })
        except Exception as e:
            llm_response_queue.put({
                "commander_id": "SYSTEM",
                "commander_shout": "The AI brain stumbles!",
                "command": "DEFAULT_ATTACK"
            })
        finally:
            llm_request_queue.task_done()

def enqueue_commander_prompt(commander: Entity, player: Entity, entities: List[Entity]):
    visible_entities = [e for e in entities if e.is_alive and abs(e.x - commander.x) <= 15 and abs(e.y - commander.y) <= 15]
    
    visible_str = json.dumps([
        {"name": e.name, "x": e.x, "y": e.y, "hp": e.hp, "max_hp": e.max_hp, "is_commander": e.is_commander}
        for e in visible_entities
    ])
    
    prompt = f"""You are a {commander.name} commanding forces in a dungeon. Analyze and respond with JSON.

Your Status:
- Position: [{commander.x}, {commander.y}]
- HP: {commander.hp} / {commander.max_hp}

Player Location: [{player.x}, {player.y}] (HP: {player.hp}/{player.max_hp})

Visible Entities:
{visible_str}

Tactical Options:
1. ATTACK_PLAYER - Move aggressively toward the player to strike
2. HOLD_POSITION - Stay put and defend your ground
3. RETREAT_TO_ROOM - Fall back to your home position [{commander.home_position[0]}, {commander.home_position[1]}]
4. DEFEND_COMMANDER - Hold the center position

Response Format (JSON only):
{{
  "commander_shout": "Your battle cry here",
  "command": "ATTACK_PLAYER|HOLD_POSITION|RETREAT_TO_ROOM|DEFEND_COMMANDER"
}}"""
    
    req = {
        "commander_id": commander.name,
        "prompt": prompt,
        "ts": time.time()
    }
    llm_request_queue.put(req)
    global llm_metrics
    llm_metrics["requests"] += 1

def process_llm_responses(entities: List[Entity]):
    while not llm_response_queue.empty():
        try:
            response = llm_response_queue.get_nowait()
            
            global llm_metrics
            llm_metrics["responses"] += 1
            if "request_ts" in response and "response_ts" in response:
                latency = (response["response_ts"] - response["request_ts"]) * 1000
                llm_metrics["total_latency_ms"] += latency
            
            commander_id = response.get("commander_id")
            commander = None
            for e in entities:
                if e.is_commander and e.name == commander_id:
                    commander = e
                    break
            
            if commander:
                commander.current_command = {
                    "command": response["command"],
                    "shout": response["commander_shout"]
                }
        except queue.Empty:
            break

def get_llm_metrics() -> Dict:
    avg_latency = 0.0
    if llm_metrics["responses"] > 0:
        avg_latency = llm_metrics["total_latency_ms"] / llm_metrics["responses"]
    return {
        "requests": llm_metrics["requests"],
        "responses": llm_metrics["responses"],
        "avg_latency_ms": avg_latency,
        "total_latency_ms": llm_metrics["total_latency_ms"]
    }
