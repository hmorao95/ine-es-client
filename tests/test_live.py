"""
This module holds an optional test against the real INE API.

Marked ``live`` and deselected by default (run it with ``uv run pytest -m live``).
"""

from __future__ import annotations  # For postponed evaluation of annotations

import pandas as pd  # For the expected first date
import pytest  # For the live marker

from ine_es import INEClient  # For the client under test


@pytest.mark.live
def test_live_cpi() -> None:
    """This function checks that the CPI annual change gives a year of monthly data, dated on the 1st."""
    client = INEClient("EN", cache_dir=None)
    df = client.series("IPC251856", start="2024", end="2024")
    assert len(df) == 12
    assert list(df["date"].dt.day.unique()) == [1]
    assert df["date"].min() == pd.Timestamp("2024-01-01")
    assert client.operation("IPC").id == 25
