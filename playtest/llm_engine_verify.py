#!/usr/bin/env python3
"""Verify the applied map and roster prompts through the local model and engine.

Captures the real prompt that ContentGenerator / LLMMapGenerator build, asks
the local Ollama model 4 times, then runs each reply through the real parser,
normalizer and MapBuilder / MobRoster code. Results are merged into the
interrogation report so the report shows engine-level compliance, not only raw
JSON checks.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import llm_interrogation as I  # noqa: E402
from src.application.services.content_generator import ContentGenerator  # noqa: E402
from src.domain.entities.core_entities import MobRoster  # noqa: E402
from src.domain.services.llm_map_generator import (  # noqa: E402
    LLMMapGenerator,
    MapReferenceError,
    normalize_map_data,
)
from src.domain.services.map_builder import MapBuilder  # noqa: E402
from src.domain.value_objects.depth_scaling import (  # noqa: E402
    depth_defense_band,
    depth_power_band,
    tier_counts_for_depth,
)
from src.domain.value_objects.design_checks import check_map_data  # noqa: E402

REPORT_PATH = ROOT / "playtest/reports/llm-interrogation-2026-12-26.json"


def summarize(samples, keys):
    n = len(samples)
    return {"n": n, "rules": {
        k: {"pass": sum(1 for s in samples if s["checks"].get(k)), "n": n}
        for k in keys
    }}


def _capture_roster_prompt():
    cg = ContentGenerator(MagicMock(), MagicMock(), {
        "dungeon": {"max_depth": 26}, "llm": {"cache_enabled": False}})
    cap = {}

    def fake_cached(key, prompt, parse):
        cap["prompt"] = prompt
        return None

    cg._generate_cached = MagicMock(side_effect=fake_cached)
    cg.generate_monster_roster("goblin", I.DEPTH, pressure=1.0)
    return cap["prompt"], cg


def run_roster(n=4):
    prompt, cg = _capture_roster_prompt()
    band = depth_power_band(I.DEPTH, 26, 1.0)
    def_band = depth_defense_band(I.DEPTH, 26, 1.0)
    counts = tier_counts_for_depth(I.DEPTH)
    samples = []
    for i in range(n):
        raw, meta = I.call_ollama(prompt)
        parsed, err = I.parse_json_reply(raw)
        checks, details = I.score_roster(parsed, err is None and isinstance(parsed, dict))
        engine = {"parsed": False}
        if isinstance(parsed, dict):
            try:
                roster = MobRoster()
                roster.add_mobs_from_dict(parsed.get("mobs", []))
                coercion = cg._coerce_roster_to_band(roster, band, def_band, counts)
                tiers = {}
                for t in roster.mobs.values():
                    name = t.tier.name.lower()
                    tiers[name] = tiers.get(name, 0) + 1
                powers = [t.power for t in roster.mobs.values()]
                engine = {
                    "parsed": True, "mobs": len(roster.mobs), "tiers": tiers,
                    "powers_ok": all(band[0] <= p <= band[1] for p in powers),
                    "tiers_ok": tiers == counts,
                    "count_ok": len(roster.mobs) == sum(counts.values()),
                    "coercion": coercion,
                }
            except Exception as exc:
                engine = {"parsed": False, "error": str(exc)}
        mobs = parsed.get("mobs", []) if isinstance(parsed, dict) else []
        names = [str(m.get("name", "")).strip().lower()
                 for m in mobs if isinstance(m, dict)]
        checks["unique_names"] = bool(names and len(names) == len(mobs)
                                      and len(set(names)) == len(names))
        checks["engine_count_ok"] = bool(engine.get("count_ok"))
        checks["engine_tiers_ok"] = bool(engine.get("tiers_ok"))
        checks["engine_powers_ok"] = bool(engine.get("powers_ok"))
        checks["engine_accepted"] = bool(
            engine.get("parsed") and engine.get("count_ok")
            and engine.get("tiers_ok") and engine.get("powers_ok"))
        checks["engine_coercion_clean"] = bool(
            engine.get("coercion") == {"power_clamped": 0, "defense_clamped": 0,
                                       "tiers_changed": 0})
        checks["all_engine_ok"] = bool(
            checks["all_rules_pass"] and checks["unique_names"]
            and checks["engine_count_ok"] and checks["engine_tiers_ok"]
            and checks["engine_powers_ok"] and checks["engine_coercion_clean"])
        samples.append({
            "i": i, "raw": raw, "parse_error": err, "parsed": parsed,
            "checks": checks, "details": {**details, "engine": engine},
            "meta": meta,
        })
        print(f"[roster:code_prompt] {i + 1}/{n} raw_all={checks['all_rules_pass']} "
              f"unique={checks['unique_names']} engine_mobs={engine.get('mobs')} "
              f"tiers={engine.get('tiers')} all_engine={checks['all_engine_ok']}",
              flush=True)
    keys = I.ROSTER_RULE_KEYS + [
        "unique_names", "engine_count_ok", "engine_tiers_ok",
        "engine_powers_ok", "engine_accepted", "engine_coercion_clean",
        "all_engine_ok"]
    return {"prompt": prompt, "prompt_sha256": I.sha16(prompt), "n": n,
            "fmt": None, "params": {}, "samples": samples,
            "summary": summarize(samples, keys)}


def run_map(n=4):
    gen = LLMMapGenerator()
    prompt = gen.build_map_prompt(
        "dungeon, depth 2, main branch.", I.WIDTH, I.HEIGHT, I.DEPTH)
    keys = ["parse_ok", "room_refs_ok", "engine_valid", "first_try_valid",
            "stairs_up_down", "rooms_in_bounds", "rooms_no_overlap",
            "rooms_4_to_8"]
    samples = []
    for i in range(n):
        raw, meta = I.call_ollama(prompt)
        parsed = gen.parse_map_response(raw)
        checks = {k: False for k in keys}
        details = {"violations": [], "errors": []}
        try:
            if parsed is None:
                raise ValueError("parse failed")
            checks["parse_ok"] = True
            data = normalize_map_data(parsed)
            checks["room_refs_ok"] = True
            chk = check_map_data(data, I.WIDTH, I.HEIGHT)
            vios = chk.get("violations", [])
            details["violations"] = vios
            checks["rooms_4_to_8"] = (
                "rooms_out_of_range" not in vios and 4 <= len(data.get("rooms", [])) <= 8)
            checks["rooms_in_bounds"] = (
                "coords_out_of_bounds" not in vios and "size_mismatch" not in vios)
            checks["rooms_no_overlap"] = "rooms_overlap" not in vios
            builder = MapBuilder.from_map_data(data)
            v1 = builder.validate_map()
            checks["first_try_valid"] = bool(v1["valid"])
            details["errors"] = list(v1["errors"])
            if not v1["valid"]:
                builder.repair_map()
                details["repaired"] = True
                details["after_repair_errors"] = list(builder.validate_map()["errors"])
            vfinal = builder.validate_map()
            checks["engine_valid"] = bool(vfinal["valid"])
            dirs = {s.direction for s in builder.stairs}
            checks["stairs_up_down"] = {"up", "down"} <= dirs
            details.update({
                "rooms": len(builder.rooms), "corridors": len(builder.corridors),
                "stairs": sorted(dirs), "entities": len(builder.entity_placements),
            })
        except MapReferenceError as exc:
            details["errors"] = [str(exc)]
        except Exception as exc:
            details["errors"] = [f"{type(exc).__name__}: {exc}"]
        checks["all_engine_ok"] = bool(
            checks["parse_ok"] and checks["room_refs_ok"]
            and checks["engine_valid"] and checks["stairs_up_down"])
        samples.append({
            "i": i, "raw": raw,
            "parse_error": None if checks["parse_ok"] else "parse/json/refs",
            "parsed": parsed, "checks": checks, "details": details, "meta": meta,
        })
        print(f"[map:code_prompt] {i + 1}/{n} refs={checks['room_refs_ok']} "
              f"engine_valid={checks['engine_valid']} "
              f"first_try={checks['first_try_valid']} "
              f"violations={details['violations']} errors={details['errors']}",
              flush=True)
    return {"prompt": prompt, "prompt_sha256": I.sha16(prompt), "n": n,
            "fmt": None, "params": {}, "samples": samples,
            "summary": summarize(samples, keys + ["all_engine_ok"])}


def main():
    report = json.loads(REPORT_PATH.read_text())
    report["variants"]["map"]["code_prompt"] = run_map(4)
    report["variants"]["roster"]["code_prompt"] = run_roster(4)
    I.attach_interrogation_summary(report)
    REPORT_PATH.write_text(json.dumps(report, indent=2, default=str) + "\n")
    I.write_markdown(REPORT_PATH.with_suffix(".md"), report)
    for kind in ("map", "roster"):
        rec = report["variants"][kind]["code_prompt"]
        print(f"SUMMARY {kind}:code_prompt n={rec['summary']['n']} " + " ".join(
            f"{k}={I.pct(v['pass'], v['n'])}"
            for k, v in rec["summary"]["rules"].items()
            if k in ("parse_ok", "room_refs_ok", "rooms_in_bounds", "engine_valid",
                     "first_try_valid", "unique_names", "engine_count_ok",
                     "engine_tiers_ok", "engine_accepted", "engine_coercion_clean",
                     "all_engine_ok")))
    print(f"wrote {REPORT_PATH}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
