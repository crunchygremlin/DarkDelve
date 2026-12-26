#!/usr/bin/env python3
"""Probe the level-theme LLM choice: tile_set distribution, prompt bias, temperature.

Builds the real level-theme prompt with ContentGenerator (stub transport) and
calls the local Ollama model directly. Sends sampling parameters under
"options" (the Ollama API shape) and also mimics the game's current payload
(temperature/top_p/num_predict at the top level) to show they are ignored.

Usage:
    venv/bin/python playtest/theme_choice_probe.py --dry-run
    venv/bin/python playtest/theme_choice_probe.py
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.application.services.content_generator import ContentGenerator  # noqa: E402
from src.domain.value_objects.theme_dials import (  # noqa: E402
    format_theme_dials,
    theme_dials,
)

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
MODEL = "qwen2.5-coder:7b-instruct"
REPORT_JSON = ROOT / "playtest/reports/theme-choice-probe-2026-12-26.json"
REPORT_MD = ROOT / "playtest/reports/theme-choice-probe-2026-12-26.md"
DEPTH = 2
BRANCH = "main"
THEME_DARK = "Echoes of Despair"
MOOD_DARK = "cynical"
THEME_BRIGHT = "A sunlit temple garden with singing fountains and white stone"
MOOD_BRIGHT = "hopeful"
THEME_CRYSTAL = "A frozen crystal cavern under the glacier"
THEME_PRISON = "A forgotten prison at the world's edge; something old waits below."
# temple and garden are the m14 bright tile options (mosan: p_my15c36j_b8dd5c).
ALLOWED_TILES = ("cave", "ruins", "crypt", "fungal", "crystal", "abyssal", "temple", "garden")


class _Capture:
    def __init__(self):
        self.prompts: List[str] = []

    def generate_json(self, prompt: str, **kwargs):
        self.prompts.append(prompt)
        return None


class _NoCache:
    def get(self, key, prompt):
        return None

    def set(self, key, prompt, response, model):
        pass


def theme_prompt(depth: int = DEPTH, entity_theme: str = THEME_DARK,
                 entity_mood: str = MOOD_DARK, dials: str = "",
                 dial_values: Any = None) -> str:
    cap = _Capture()
    cg = ContentGenerator(cap, _NoCache(), {"llm": {"cache_enabled": False},
                                            "dungeon": {"max_depth": 26}})
    cg.generate_level_theme(depth, BRANCH, entity_theme=entity_theme,
                            entity_mood=entity_mood, dials=dials,
                            dial_values=dial_values)
    return cap.prompts[-1]


def example_tile_prompt(base: str, tile: str) -> str:
    return re.sub(r'"tile_set": "[^"]*"', f'"tile_set": "{tile}"', base, count=1)


def explicit_no_crypt_prompt(base: str) -> str:
    if "do not default to crypt" in base.lower():
        return base
    return base.replace(
        "Match the name, description and hazards to this theme, mood and tone.\n",
        "Match the name, description and hazards to this theme, mood and tone.\n"
        "The tile_set MUST fit the theme; do not default to crypt.\n",
        1,
    )


def dials_prompt(grit: int, alignment: int) -> Tuple[str, str, dict]:
    cfg = {"dungeon_master": {"theme_dials": {
        "grit": grit, "alignment": alignment, "genre": ""}}}
    line = format_theme_dials(cfg)
    values = theme_dials(cfg)
    return theme_prompt(dials=line, dial_values=values), line, values


def parse_reply(raw: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not raw:
        return None, "empty reply"
    start = raw.find("{")
    end = raw.rfind("}") + 1
    if start < 0 or end <= 0:
        return None, "no JSON object found"
    try:
        return json.loads(raw[start:end]), None
    except (json.JSONDecodeError, ValueError) as exc:
        return None, f"JSON error: {exc}"


def call_model(prompt: str, *, temperature: float, top_p: float = 0.9,
               num_predict: int = 1024, options_style: str = "options",
               timeout: float = 180.0) -> Tuple[str, Dict[str, Any]]:
    payload: Dict[str, Any] = {
        "model": MODEL,
        "prompt": prompt,
        "stream": False,
        "keep_alive": "2h",
        "num_ctx": 4096,
    }
    if options_style == "options":
        payload["options"] = {
            "temperature": temperature,
            "top_p": top_p,
            "num_predict": num_predict,
        }
    else:
        # Exact shape OllamaService.generate sends today.
        payload["temperature"] = temperature
        payload["top_p"] = top_p
        payload["num_predict"] = num_predict
    started = time.time()
    req = urllib.request.Request(
        OLLAMA_URL, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        meta = {
            "latency_ms": round((time.time() - started) * 1000, 1),
            "eval_count": data.get("eval_count"),
            "done_reason": data.get("done_reason"),
            "options_style": options_style,
            "temperature_sent": temperature,
        }
        return (data.get("response") or "").strip(), meta
    except Exception as exc:  # noqa: BLE001 - keep the sample record
        return "", {
            "latency_ms": round((time.time() - started) * 1000, 1),
            "error": f"{type(exc).__name__}: {exc}",
            "options_style": options_style,
            "temperature_sent": temperature,
        }


def run_condition(name: str, prompt: str, n: int, *, temperature: float,
                  options_style: str = "options") -> Dict[str, Any]:
    samples = []
    for i in range(n):
        raw, meta = call_model(prompt, temperature=temperature,
                               options_style=options_style)
        parsed, err = parse_reply(raw)
        parsed = parsed if isinstance(parsed, dict) else {}
        tiles = parsed.get("tile_set")
        rec = {
            "i": i,
            "raw": raw,
            "parse_error": err,
            "tile_set": tiles if isinstance(tiles, str) else None,
            "monster_theme": parsed.get("monster_theme"),
            "loot_theme": parsed.get("loot_theme"),
            "hazards": parsed.get("hazards"),
            "name": parsed.get("name"),
            "meta": meta,
        }
        samples.append(rec)
        print(f"[{name}] {i + 1}/{n} tile={rec['tile_set']} "
              f"monster={rec['monster_theme']} name={rec['name']} "
              f"({meta.get('latency_ms')} ms)", flush=True)
    tile_counts = Counter((s["tile_set"] or "MISSING") for s in samples)
    monster_counts = Counter((s["monster_theme"] or "MISSING") for s in samples)
    loot_counts = Counter((s["loot_theme"] or "MISSING") for s in samples)
    name_words = Counter()
    for s in samples:
        nm = (s["name"] or "").lower()
        for word in ("crypt", "tomb", "grave", "catacomb", "sepulch"):
            if word in nm:
                name_words[word] += 1
    return {
        "name": name,
        "n": n,
        "temperature": temperature,
        "options_style": options_style,
        "prompt_sha256": __import__("hashlib").sha256(
            prompt.encode("utf-8")).hexdigest()[:16],
        "prompt": prompt,
        "tile_counts": dict(tile_counts),
        "monster_counts": dict(monster_counts),
        "loot_counts": dict(loot_counts),
        "name_crypt_words": dict(name_words),
        "parse_ok": sum(1 for s in samples if s["parse_error"] is None),
        "samples": samples,
    }


def build_conditions() -> Dict[str, Dict[str, Any]]:
    base = theme_prompt()
    prison = theme_prompt(entity_theme=THEME_PRISON, entity_mood=MOOD_DARK)
    bright = theme_prompt(entity_theme=THEME_BRIGHT, entity_mood=MOOD_BRIGHT)
    crystal = theme_prompt(entity_theme=THEME_CRYSTAL, entity_mood=MOOD_DARK)
    dials_text, _line, _values = dials_prompt(grit=-2, alignment=2)
    gritty_text, _gline, _gvalues = dials_prompt(grit=2, alignment=-2)
    return {
        # Temperature sweep with the correct Ollama payload ("options").
        "options_temp0.0": {"prompt": base, "temperature": 0.0, "n": 5},
        "options_temp0.7": {"prompt": base, "temperature": 0.7, "n": 6},
        "options_temp1.0": {"prompt": base, "temperature": 1.0, "n": 5},
        "options_temp1.3": {"prompt": base, "temperature": 1.3, "n": 5},
        # Same prompt with the payload shape the game sends now (top-level).
        "game_payload_temp0.0": {"prompt": base, "temperature": 0.0, "n": 4,
                                 "options_style": "top_level"},
        "game_payload_temp0.7": {"prompt": base, "temperature": 0.7, "n": 4,
                                 "options_style": "top_level"},
        # Prompt-bias probes at temp 0.7.
        "example_ruins": {"prompt": example_tile_prompt(base, "ruins"),
                          "temperature": 0.7, "n": 5},
        "example_crystal": {"prompt": example_tile_prompt(base, "crystal"),
                            "temperature": 0.7, "n": 5},
        "explicit_no_crypt": {"prompt": explicit_no_crypt_prompt(base),
                              "temperature": 0.7, "n": 5},
        # Context probes: does a clearly non-crypt theme move tile_set?
        "theme_prison": {"prompt": prison, "temperature": 0.7, "n": 4},
        "theme_bright_garden": {"prompt": bright, "temperature": 0.7, "n": 4},
        "theme_crystal_cavern": {"prompt": crystal, "temperature": 0.7, "n": 4},
        # Dials probe: clean + good picks a bright tile; gritty + evil does not.
        "dials_clean_good": {"prompt": dials_text, "temperature": 0.7, "n": 5},
        "dials_gritty_evil": {"prompt": gritty_text, "temperature": 0.7, "n": 4},
    }


def write_markdown(path: Path, report: Dict[str, Any]) -> None:
    lines = [
        "# Level-theme choice probe (2026-12-26)",
        "",
        f"- Model: {report['meta']['model']}",
        f"- Time: {report['meta']['timestamp']}",
        f"- Prompt params: {json.dumps(report['meta']['params'])}",
        f"- Current prompt sha256: {report['meta']['base_prompt_sha256']}",
        f"- Base prompt says crypt example: "
        f"{report['meta']['base_has_crypt_example']}",
        "",
        "## Tile-set distribution per condition",
        "",
        "| condition | n | temp | payload | tiles | crypt % | monsters | names with crypt/tomb/grave |",
        "|---|---:|---:|---|---|---:|---|---|",
    ]
    for name, rec in report["conditions"].items():
        tiles = ", ".join(f"{k}={v}" for k, v in sorted(rec["tile_counts"].items()))
        mons = ", ".join(f"{k}={v}" for k, v in sorted(rec["monster_counts"].items()))
        crypt = rec["tile_counts"].get("crypt", 0)
        pct = round(100.0 * crypt / max(1, rec["n"]))
        words = ", ".join(f"{k}={v}" for k, v in sorted(rec["name_crypt_words"].items())) or "-"
        lines.append(
            f"| {name} | {rec['n']} | {rec['temperature']} | {rec['options_style']} "
            f"| {tiles} | {pct}% | {mons} | {words} |"
        )
    lines += [
        "",
        "## Prompt (base condition)",
        "",
        "```",
        report["conditions"]["options_temp0.7"]["prompt"],
        "```",
        "",
        "## Finding notes",
        "",
        f"- Base prompt has a hardcoded crypt example: "
        f"{report['meta']['base_has_crypt_example']}; always-on anti-default rule: "
        f"{report['meta']['base_has_anti_crypt_rule']}.",
        "- When the JSON example hardcoded crypt, the model copied it at every "
        "temperature tested (0.0, 0.7, 1.0, 1.3).",
        "- The game previously sent temperature/top_p/num_predict at the top level "
        "of the Ollama request, where Ollama ignores them.",
        "",
    ]
    path.write_text("\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--out", default=str(REPORT_JSON))
    parser.add_argument("--samples", type=int, default=0,
                        help="override sample count for every condition")
    args = parser.parse_args()

    conditions = build_conditions()
    base = conditions["options_temp0.7"]["prompt"]
    if args.dry_run:
        assert '"tile_set": "crypt"' not in base
        assert '"tile_set": "<one allowed tile_set word>"' in base
        assert "do not default to crypt" in base.lower()
        assert "level name must be new" in base.lower()
        assert '"tile_set": "ruins"' in conditions["example_ruins"]["prompt"]
        assert "grit -2" in conditions["dials_clean_good"]["prompt"]
        assert "temple garden" in conditions["theme_bright_garden"]["prompt"]
        assert "temple, garden" in conditions["dials_clean_good"]["prompt"]
        assert "clear fountain" in conditions["dials_clean_good"]["prompt"]
        assert "dials_gritty_evil" in conditions
        payload_ok = {"model": MODEL, "options": {"temperature": 0.7}}
        payload_game = {"model": MODEL, "temperature": 0.7}
        assert "options" in payload_ok and "options" not in payload_game
        for name, rec in conditions.items():
            print(f"{name}: n={rec['n']} temp={rec['temperature']} "
                  f"style={rec.get('options_style', 'options')} "
                  f"chars={len(rec['prompt'])}")
        print("dry-run ok")
        return 0

    try:
        urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=5).read()
    except Exception as exc:  # noqa: BLE001
        print(f"Ollama not reachable: {exc}", file=sys.stderr)
        return 2

    started = time.time()
    results: Dict[str, Any] = {}
    for name, spec in conditions.items():
        n = args.samples or spec["n"]
        results[name] = run_condition(
            name, spec["prompt"], n,
            temperature=spec["temperature"],
            options_style=spec.get("options_style", "options"),
        )
    report = {
        "meta": {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "model": MODEL,
            "params": {"temperature": 0.7, "top_p": 0.9,
                       "num_predict": 1024, "num_ctx": 4096},
            "base_prompt_sha256": __import__("hashlib").sha256(
                base.encode("utf-8")).hexdigest()[:16],
            "base_has_crypt_example": '"tile_set": "crypt"' in base,
            "base_has_anti_crypt_rule": "do not default to crypt" in base.lower(),
            "elapsed_s": round(time.time() - started, 1),
        },
        "conditions": results,
    }
    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    write_markdown(out.with_suffix(".md"), report)
    print(f"wrote {out} and {out.with_suffix('.md')}")
    for name, rec in results.items():
        tiles = ", ".join(f"{k}={v}" for k, v in sorted(rec["tile_counts"].items()))
        crypt = rec["tile_counts"].get("crypt", 0)
        print(f"SUMMARY {name} n={rec['n']} crypt={crypt}/{rec['n']} "
              f"tiles=[{tiles}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
