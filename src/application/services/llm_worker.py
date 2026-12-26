"""LLM worker thread for background processing of LLM requests.

Corpse-line pool is generated synchronously in game.py instead (mosan: p_my15c36p_a7d569).
"""

import time
import threading
from typing import Optional, Any, Dict
from queue import Queue, Empty

from src.domain.value_objects.llm_logging import LLMLogger, LLMCallLog
from src.domain.agents.dungeon_master_agent import DungeonMasterAgent
from src.domain.value_objects.perception import PerceptionStatus


def llm_worker_func(
    request_queue: Queue,
    response_queue: Queue,
    dm_agent: DungeonMasterAgent,
    llm_logger: LLMLogger,
    max_calls_per_turn: int = 5,
):
    """Background worker that processes LLM requests from the queue.
    
    Args:
        request_queue: Queue to read LLM requests from
        response_queue: Queue to put LLM responses to
        dm_agent: DungeonMasterAgent for generating behavior scripts
        llm_logger: Logger for recording LLM calls
        max_calls_per_turn: Maximum calls allowed per game turn
    """
    calls_this_turn = 0
    last_turn = -1
    
    while True:
        try:
            # Get request with timeout to allow checking turn changes
            request = request_queue.get(timeout=0.5)
            
            if request is None:
                # Shutdown signal
                break
            
            # Reset call counter if turn changed
            current_turn = request.get('turn_number', 0)
            if current_turn != last_turn:
                calls_this_turn = 0
                last_turn = current_turn
            
            # Check throttle limit: applies to behavior calls only, so a
            # background floor_plan or map_generation request queued on the
            # same turn as a behavior call is not silently dropped.
            call_type = request.get('type', 'behavior')
            if call_type == 'behavior' and calls_this_turn >= max_calls_per_turn:
                response_queue.put({
                    'entity_id': request.get('entity_id'),
                    'error': 'max_calls_exceeded',
                    'success': False,
                })
                request_queue.task_done()
                continue
            
            start_time = time.time()
            
            try:
                if call_type == 'behavior':
                    # Convert perception dict to PerceptionStatus object if needed
                    perception_data = request.get('perception', {})
                    perception = (
                        PerceptionStatus.from_dict(perception_data)
                        if isinstance(perception_data, dict)
                        else perception_data
                    )
                    result = dm_agent.generate_behavior_script(
                        entity_id=request.get('entity_id', ''),
                        mob_type=request.get('mob_type', 'default'),
                        perception=perception,
                        social_context=request.get('social_context', ''),
                        valid_conditions=request.get('valid_conditions', []),
                        valid_actions=request.get('valid_actions', []),
                    )
                    
                    response_queue.put({
                        'entity_id': request.get('entity_id'),
                        'behavior_script': result.to_dict() if result else None,
                        'success': result is not None,
                    })
                    
                    # Log the call
                    latency = (time.time() - start_time) * 1000
                    llm_logger.log_call(LLMCallLog(
                        call_id=f"behavior_{request.get('entity_id')}_{time.time()}",
                        timestamp=start_time,
                        context="behavior_generation",
                        entity_id=request.get('entity_id'),
                        prompt_summary=request.get('prompt_summary', '')[:200],
                        response_summary=str(result)[:200] if result else '',
                        latency_ms=latency,
                        tokens_used=0,
                        success=result is not None,
                        turn_number=current_turn,
                        call_type='behavior_generation',
                    ))
                    
                elif call_type == 'run_theme':
                    # Strategy call: pick the run theme/mood in the background (mosan: p_mxwe83yx_d93bf4).
                    dm_agent.set_run_theme()
                    response_queue.put({
                        'type': 'run_theme',
                        'success': True,
                    })
                    latency = (time.time() - start_time) * 1000
                    llm_logger.log_call(LLMCallLog(
                        call_id=f"run_theme_{time.time()}",
                        timestamp=start_time,
                        context="run_theme",
                        entity_id=None,
                        prompt_summary=request.get('prompt_summary', 'Run theme')[:200],
                        response_summary=str(dm_agent.get_theme())[:200],
                        latency_ms=latency,
                        tokens_used=0,
                        success=True,
                        turn_number=current_turn,
                        call_type='run_theme',
                    ))

                elif call_type == 'floor_plan':
                    # Strategy call: floor plan in background, applied on next floor (mosan: p_mxye2urj_c84dd3).
                    result = dm_agent.design_floor_plan(
                        depth=request.get('depth', 1),
                        branch=request.get('branch', 'main'),
                        pressure=request.get('pressure', 1.0),
                        theme=request.get('theme', ''),
                        mood=request.get('mood', ''),
                        stones_taken=request.get('stones_taken', 0),
                        player_power=request.get('player_power', 0),
                        last_floor=request.get('last_floor', ''),
                        knobs=request.get('knobs', ''),
                        player_stats=request.get('player_stats', ''),
                        level_history=request.get('level_history', ''),
                        current_depth=request.get('current_depth', 0),
                        current_mobs=request.get('current_mobs', ''),
                        previous_mobs=request.get('previous_mobs', ''),
                        dials=request.get('dials', ''),
                    )
                    response_queue.put({
                        'type': 'floor_plan',
                        'depth': request.get('depth', 1),
                        'branch': request.get('branch', 'main'),
                        'floor_plan': result,
                        'success': result is not None,
                    })
                    latency = (time.time() - start_time) * 1000
                    llm_logger.log_call(LLMCallLog(
                        call_id=f"floor_plan_{time.time()}",
                        timestamp=start_time,
                        context="floor_plan",
                        entity_id=None,
                        prompt_summary=request.get('prompt_summary', 'Floor plan')[:200],
                        response_summary=str(result)[:200] if result else '',
                        latency_ms=latency,
                        tokens_used=0,
                        success=result is not None,
                        turn_number=current_turn,
                        call_type='floor_plan',
                    ))

                elif call_type == 'clues':
                    # Strategy call: clue directives in background, applied on next floor (mosan: p_mxye2urj_c84dd3).
                    result = dm_agent.generate_clue_directives(
                        depth=request.get('depth', 1),
                        branch=request.get('branch', 'main'),
                        max_clues=request.get('max_clues', 3),
                        floor_goal=request.get('floor_goal', ''),
                        tone=request.get('tone', ''),
                    )
                    response_queue.put({
                        'type': 'clues',
                        'depth': request.get('depth', 1),
                        'branch': request.get('branch', 'main'),
                        'clues': [c.__dict__ for c in (result or [])],
                        'success': result is not None,
                    })
                    latency = (time.time() - start_time) * 1000
                    llm_logger.log_call(LLMCallLog(
                        call_id=f"clues_{time.time()}",
                        timestamp=start_time,
                        context="clues",
                        entity_id=None,
                        prompt_summary=request.get('prompt_summary', 'Clue directives')[:200],
                        response_summary=str(len(result or []))[:200],
                        latency_ms=latency,
                        tokens_used=0,
                        success=result is not None,
                        turn_number=current_turn,
                        call_type='clues',
                    ))

                elif call_type == 'level_design':
                    # Level design call
                    result = dm_agent.design_level(
                        player_profile=request.get('player_profile'),
                        level_number=request.get('level_number', 1),
                        map_data=request.get('map_data'),
                    )
                    
                    response_queue.put({
                        'level_config': result,
                        'success': result is not None,
                    })
                    
                    latency = (time.time() - start_time) * 1000
                    llm_logger.log_call(LLMCallLog(
                        call_id=f"level_{time.time()}",
                        timestamp=start_time,
                        context="level_design",
                        entity_id=None,
                        prompt_summary=request.get('prompt_summary', '')[:200],
                        response_summary=str(result)[:200] if result else '',
                        latency_ms=latency,
                        tokens_used=0,
                        success=result is not None,
                        turn_number=current_turn,
                        call_type='level_design',
                    ))

                elif call_type == 'content_items':
                    result = dm_agent.generate_item_batch(
                        tags=request.get('tags', []),
                        count=request.get('count', 5),
                        player_summary=request.get('player_summary', 'Unknown'),
                    )
                    response_queue.put({
                        'content_type': 'items',
                        'data': result,
                        'success': result is not None,
                    })

                elif call_type == 'content_monsters':
                    result = dm_agent.generate_monster_batch(
                        tags=request.get('tags', []),
                        count=request.get('count', 4),
                        tier=request.get('tier', 3),
                        player_summary=request.get('player_summary', 'Unknown'),
                    )
                    response_queue.put({
                        'content_type': 'monsters',
                        'data': result,
                        'success': result is not None,
                    })

                elif call_type == 'map_generation':
                    # Map generation call - delegate to agent
                    result = dm_agent.generate_map(
                        description=request.get('description', ''),
                        width=request.get('width', 60),
                        height=request.get('height', 40),
                        depth=request.get('depth', 1),
                    )
                    response_queue.put({
                        'type': 'map_generation',
                        'depth': request.get('depth', 1),
                        'width': request.get('width', 60),
                        'height': request.get('height', 40),
                        'map_data': result.get_map_data() if result else None,  # MapBuilder uses get_map_data (mosan: p_my11r0mt_7379a5)
                        'design_validation': getattr(result, '_design_validation', None) if result else None,
                        'success': result is not None,
                    })
                    # Log accepted maps so telemetry shows them; rejected maps are
                    # logged with their validation errors by the generator.
                    if result is not None:
                        latency = (time.time() - start_time) * 1000
                        llm_logger.log_call(LLMCallLog(
                            call_id=f"map_generation_{time.time()}",
                            timestamp=start_time,
                            context="map_generation",
                            entity_id=None,
                            prompt_summary=request.get('prompt_summary', 'Map')[:200],
                            response_summary=f"{result.width}x{result.height} rooms={len(result.rooms)}",
                            latency_ms=latency,
                            tokens_used=0,
                            success=True,
                            turn_number=current_turn,
                            call_type='map_generation',
                        ))

                elif call_type == 'evolved_roster':
                    # Evolved roster call
                    result = dm_agent.design_evolved_level(
                        context=request.get('evolution_context', {}),
                        level_number=request.get('depth', 1),
                    )
                    response_queue.put({
                        'content_type': 'evolved_roster',
                        'data': result,
                        'success': bool(result),
                    })

                elif call_type == 'behavior_with_context':
                    # Behavior with context call
                    # Convert perception dict to PerceptionStatus object if needed
                    perception_data = request.get('perception', {})
                    perception = (
                        PerceptionStatus.from_dict(perception_data)
                        if isinstance(perception_data, dict)
                        else perception_data
                    )
                    result = dm_agent.generate_behavior_script(
                        entity_id=request.get('entity_id', ''),
                        mob_type=request.get('mob_type', 'default'),
                        perception=perception,
                        social_context=f"original context\nDM Narrative: {request.get('dm_narrative_context', '')}",
                        valid_conditions=request.get('valid_conditions', []),
                        valid_actions=request.get('valid_actions', []),
                    )
                    response_queue.put({
                        'entity_id': request.get('entity_id'),
                        'behavior_script': result.to_dict() if result else None,
                        'success': result is not None,
                    })
                
                calls_this_turn += 1
                
            except Exception as e:
                latency = (time.time() - start_time) * 1000
                response_queue.put({
                    'entity_id': request.get('entity_id'),
                    'error': str(e),
                    'success': False,
                })
                
                llm_logger.log_call(LLMCallLog(
                    call_id=f"error_{time.time()}",
                    timestamp=start_time,
                    context=call_type,
                    entity_id=request.get('entity_id'),
                    prompt_summary=request.get('prompt_summary', '')[:200],
                    response_summary='',
                    latency_ms=latency,
                    tokens_used=0,
                    success=False,
                    error=str(e),
                    turn_number=current_turn,
                    call_type=f'{call_type}_error',
                ))
            
            request_queue.task_done()
            
        except Empty:
            # No request available, continue loop
            continue
        except Exception as e:
            # Log unexpected errors but keep worker running
            print(f"LLM worker error: {e}")


class LLMWorker:
    """Extended LLM worker for player stats evaluation."""

    def __init__(self, ollama_service=None, dm_agent=None):
        """Initialize the LLM worker.

        Args:
            ollama_service: Optional OllamaService instance
            dm_agent: Optional DungeonMasterAgent instance
        """
        self.ollama_service = ollama_service
        self.dm_agent = dm_agent