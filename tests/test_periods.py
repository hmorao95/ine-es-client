"""This module tests the date helpers (``ine_es.periods``): epochs and period bounds."""

from __future__ import annotations  # For postponed evaluation of annotations

from datetime import date  # For the date bounds
from typing import Literal  # For the unit of an epoch

import pandas as pd  # For epoch series and timestamps
import pytest  # For parametrising and expected errors

from ine_es import date_range, epoch_to_madrid  # For the date helpers under test


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (None, None, ":"),
        ("2024", None, "20240101:"),
        (None, "2024", ":20241231"),
        ("2024-Q2", "2024-Q2", "20240401:20240630"),
        ("2Q2024", "2Q2024", "20240401:20240630"),
        ("24Q2", "24Q2", "20240401:20240630"),
        ("2024-06", "2024-06", "20240601:20240630"),
        ("202406", "202407", "20240601:20240731"),
        (2020, 2021, "20200101:20211231"),
        ("2024-06-15", "2024-06-20", "20240615:20240620"),
        (date(2024, 2, 1), date(2024, 2, 29), "20240201:20240229"),
    ],
)
def test_date_range(
    start: str | int | date | None, end: str | int | date | None, expected: str
) -> None:
    """This function checks that both bounds are inclusive periods; an end covers its whole period."""
    assert date_range(start, end) == expected


def test_date_range_rejects_reversed_and_bad_bounds() -> None:
    """This function checks that a start after the end, or text that is no period, is an error."""
    with pytest.raises(ValueError, match="is after"):
        date_range("2025", "2024")
    with pytest.raises(ValueError, match="Cannot parse"):
        date_range("soon")


@pytest.mark.parametrize(
    "bound",
    [
        "01/02/2024",
        "24-06-15",
        "15/06/24",
        "Jun-24",
        "06/24",
        "Jun",
        "M06 2024",
        "M6 2024",
        "M062024",
        "2024-T2",
        "2T2024",
    ],
)
def test_date_range_rejects_unclear_bounds(bound: str) -> None:
    """This function checks that a bound whose day, month or year is a guess is an error, as start and as end."""
    with pytest.raises(ValueError, match="Cannot parse"):
        date_range(bound)
    with pytest.raises(ValueError, match="Cannot parse"):
        date_range(None, bound)


def test_epoch_to_madrid_is_local_midnight() -> None:
    """This function checks that INE's epochs are Madrid midnight: in winter, summer and before 1940."""
    millis = pd.Series([1761951600000, 1688162400000, -946771200000, None])
    out = epoch_to_madrid(millis)
    assert list(out[:3]) == [
        pd.Timestamp("2025-11-01"),
        pd.Timestamp("2023-07-01"),
        pd.Timestamp("1940-01-01"),
    ]
    assert pd.isna(out[3])
    assert out.dtype == "datetime64[ns]"


def test_epoch_to_madrid_keeps_missing_epochs_from_pandas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """This function checks that ``to_datetime``, which fails on a missing epoch at random in pandas 2, gets none."""
    to_datetime = pd.to_datetime

    def strict(values: pd.Series, *, unit: Literal["ms"], utc: bool) -> pd.Series:
        assert values.notna().all()
        return to_datetime(values, unit=unit, utc=utc)

    monkeypatch.setattr(pd, "to_datetime", strict)
    out = epoch_to_madrid(pd.Series([2674800000, None]))
    assert out[0] == pd.Timestamp("1970-02-01")
    assert pd.isna(out[1])


@pytest.mark.parametrize(
    ("millis", "expected"),
    [
        (2674800000, "1970-02-01"),  # the first month INE dates
        (0, "1970-01-01 01:00"),
        (-3600000, "1970-01-01"),
        # Until 1901 Madrid was 14 minutes and 44 seconds behind UTC.
        (-2208987916000, "1900-01-01"),
    ],
)
def test_epoch_to_madrid_around_1970(millis: int, expected: str) -> None:
    """This function checks zero and negative epochs, and an offset that is no whole hour."""
    assert epoch_to_madrid(pd.Series([millis]))[0] == pd.Timestamp(expected)
