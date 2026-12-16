from pathlib import Path

import pytest

from app.evaluation.cache import Cache, cache_key


def test_put_then_get_and_no_temporary_file_left(tmp_path: Path) -> None:
    cache = Cache(tmp_path / "llm")
    key = cache_key(kind="answer", model="m", prompt="p")
    assert cache.get(key) is None
    cache.put(key, {"text": "é [1]", "total_ms": 12.5})
    assert cache.get(key) == {"text": "é [1]", "total_ms": 12.5}
    assert [p.name for p in (tmp_path / "llm").iterdir()] == [f"{key}.json"]


def test_any_key_part_change_is_a_miss(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    parts = {"kind": "judge", "model": "m", "prompt": "p", "max_output_tokens": 8192}
    cache.put(cache_key(**parts), {"v": 1})
    for change in ({"model": "m2"}, {"prompt": "p2"}, {"max_output_tokens": 4096}):
        assert cache.get(cache_key(**(parts | change))) is None
    assert cache_key(**dict(reversed(parts.items()))) == cache_key(**parts)  # order-independent


def test_a_damaged_entry_is_a_miss(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    (tmp_path / "k.json").write_text("{truncated", encoding="utf-8")
    assert cache.get("k") is None


def test_a_failed_write_keeps_the_old_entry_and_leaves_no_temp_file(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    cache.put("k", {"v": 1})
    with pytest.raises(TypeError):
        cache.put("k", {"v": object()})  # not JSON-serializable: fails mid-write
    assert cache.get("k") == {"v": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["k.json"]
