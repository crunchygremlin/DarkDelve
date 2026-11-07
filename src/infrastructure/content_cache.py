"""SQLite-backed cache for LLM-generated content."""

import hashlib
import sqlite3
from pathlib import Path
from typing import Optional


class ContentCache:
    """Persistent SQLite cache for LLM generations"""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self._init_db()

    def _init_db(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS generations (
                key TEXT PRIMARY KEY,
                prompt_hash TEXT,
                response TEXT,
                model TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                use_count INTEGER DEFAULT 0
            )
        """)
        self.conn.commit()

    def get(self, key: str, prompt: str) -> Optional[str]:
        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()[:16]
        row = self.conn.execute(
            "SELECT response FROM generations WHERE key=? AND prompt_hash=?",
            (key, prompt_hash)
        ).fetchone()
        if row:
            self.conn.execute(
                "UPDATE generations SET use_count=use_count+1 WHERE key=?", (key,)
            )
            self.conn.commit()
            return row[0]
        return None

    def set(self, key: str, prompt: str, response: str, model: str):
        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()[:16]
        self.conn.execute(
            "INSERT OR REPLACE INTO generations (key, prompt_hash, response, model) VALUES (?,?,?,?)",
            (key, prompt_hash, response, model)
        )
        self.conn.commit()
