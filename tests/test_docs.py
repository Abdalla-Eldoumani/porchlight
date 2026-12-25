"""The page in docs/ loads the server's files by name, so each one has to be on its list."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_the_page_in_docs_loads_every_file_the_server_needs():
    listed = re.findall(r'"((?:server|data)/[^"]+)"', (ROOT / "docs" / "server.js").read_text(encoding="utf-8"))
    there = [p.relative_to(ROOT).as_posix() for d in ("server", "data") for p in (ROOT / d).iterdir()
             if p.suffix in (".py", ".sql", ".json", ".csv") and p.name != "__init__.py"]
    assert sorted(listed) == sorted(there)
