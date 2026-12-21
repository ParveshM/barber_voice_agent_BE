"""CLAUDE.md section 5: app/voice only calls the queue module through app.queue.service."""

import ast
from pathlib import Path

VOICE_DIR = Path(__file__).resolve().parents[2] / "app" / "voice"
ALLOWED = "app.queue.service"


def _queue_imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
        elif isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        else:
            continue
        found.extend(n for n in names if n.startswith("app.queue"))
    return found


def test_voice_imports_only_the_queue_service() -> None:
    files = sorted(VOICE_DIR.rglob("*.py"))
    assert files, "no voice modules found"
    offending = {
        str(path.relative_to(VOICE_DIR)): imports
        for path in files
        if (
            imports := [
                i for i in _queue_imports(path) if i != ALLOWED and not i.startswith(ALLOWED + ".")
            ]
        )
    }
    assert offending == {}
