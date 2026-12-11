"""Optional test against the real INE API.

Marked ``live`` and deselected by default (run it with ``uv run pytest -m live``).
"""

from __future__ import annotations

import pandas as pd
import pytest

from ine_es import INEClient


@pytest.mark.live
def test_live_cpi() -> None:
    """The CPI annual change: a year of monthly data, dated on the 1st."""
    client = INEClient("EN", cache_dir=None)
    df = client.series("IPC251856", start="2024", end="2024")
    assert len(df) == 12
    assert list(df["date"].dt.day.unique()) == [1]
    assert df["date"].min() == pd.Timestamp("2024-01-01")
    assert client.operation("IPC").id == 25
