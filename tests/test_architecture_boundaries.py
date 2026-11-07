"""Architecture boundary tests for the extraction plan."""

import ast
from pathlib import Path


# These modules still need monolith-only types or lazily construct Game. They are
# Phase B/C blockers, not an endorsement of new src/ -> darkdelve imports.
KNOWN_CYCLES = {
    "application/services/floor1_spawner.py",
    "domain/services/map_builder.py",
    "infrastructure/services/mcp_integration.py",
}


def test_no_src_module_imports_darkdelve():
    src = Path(__file__).resolve().parents[1] / "src"
    offenders = []

    for path in src.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            else:
                continue
            if any(name == "darkdelve" or name.startswith("darkdelve.") for name in names):
                offenders.append(str(path.relative_to(src)))

    unexpected = sorted(set(offenders) - KNOWN_CYCLES)
    assert unexpected == [], f"new src/ -> darkdelve imports: {unexpected}"
