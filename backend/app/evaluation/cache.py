"""File cache for evaluation LLM results: one JSON file per key, written atomically.

Keys hash everything that can change a result (model, thinking level, environment, prompts
rendered with a placeholder nonce, schema, output limit, pipeline version), so a hit is only
ever a result of the same request. Entries keep their original latency and timestamp.
"""

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

# Stands in for the random nonce when a prompt is rendered for a key; real calls never use it.
PLACEHOLDER_NONCE = "0" * 16


def cache_key(**parts: object) -> str:
    encoded = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class Cache:
    def __init__(self, root: Path) -> None:
        self._root = root

    def get(self, key: str) -> dict[str, Any] | None:
        path = self._root / f"{key}.json"
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None  # a damaged entry is a miss; the next put replaces it
        return value if isinstance(value, dict) else None

    def put(self, key: str, value: dict[str, Any]) -> None:
        """Write to a temporary file, then rename: a crash never leaves a partial entry."""
        self._root.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self._root, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(value, f, ensure_ascii=False)
            os.replace(tmp, self._root / f"{key}.json")
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
