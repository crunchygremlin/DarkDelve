"""Run-history highscores used by the runtime game."""

import json
import time
from pathlib import Path
from typing import Dict, List

from src.application.game_session.game_state import GameState

class HighScores:
    def __init__(self, path: Path):
        self.path = path
        self.scores: List[Dict] = []
        self.load()
    
    def load(self):
        if self.path.exists():
            try:
                with open(self.path) as f:
                    self.scores = json.load(f)
            except:
                self.scores = []
    
    def save(self):
        with open(self.path, 'w') as f:
            json.dump(self.scores, f, indent=2)
    
    def add(self, state: GameState):
        entry = {
            "name": state.player_name,
            "class": state.player_class,
            "score": state.calculate_score(),
            "depth": state.depth,
            "kills": state.kills,
            "turns": state.turn,
            "cause": state.death_cause,
            "date": time.strftime("%Y-%m-%d %H:%M"),
            "seed": state.seed,
        }
        self.scores.append(entry)
        self.scores.sort(key=lambda x: x["score"], reverse=True)
        self.scores = self.scores[:20]
        self.save()
    
    def get_display(self) -> List[str]:
        lines = ["═ HIGH SCORES ═"]
        for i, entry in enumerate(self.scores[:10], 1):
            lines.append(f"{i:2}. {entry['name']:12} {entry['class']:8} {entry['score']:6}  D:{entry['depth']:2}  {entry['date']}")
        return lines
