import pytest


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Tests marked gemini spend real API quota: run them only when -m names gemini."""
    if "gemini" in (config.getoption("markexpr") or ""):
        return
    skip = pytest.mark.skip(reason="calls the real Gemini API: run with -m gemini")
    for item in items:
        if "gemini" in item.keywords:
            item.add_marker(skip)
