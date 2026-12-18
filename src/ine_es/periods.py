"""
This module handles INE dates and period bounds: ``Fecha`` epochs and the ``date`` parameter.

Pure helpers, with no HTTP.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pandas as pd  # For the epoch series and timestamps
from wrapkit.frames import period_end, period_start  # For the period bounds of a label

if TYPE_CHECKING:
    from datetime import date  # For the date bound type hints


# INE's dates are midnight, Madrid time.
_TZ = "Europe/Madrid"


def epoch_to_madrid(millis: pd.Series) -> pd.Series:
    """
    This function turns INE ``Fecha`` epochs (milliseconds) into naive Madrid date-times.

    INE stores the local (Madrid) time: a monthly observation for November
    2025 is ``1761951600000``, 2025-10-31 23:00 UTC. Read as UTC the date
    would fall on the previous day; in Madrid time it is 2025-11-01 00:00.

    Args:
        millis (pd.Series): Epochs in milliseconds (missing values allowed).

    Returns:
        pd.Series: ``datetime64[ns]`` values without a time zone.
    """
    stamps = pd.to_datetime(pd.to_numeric(millis), unit="ms", utc=True)
    return stamps.dt.tz_convert(_TZ).dt.tz_localize(None).astype("datetime64[ns]")


def date_range(
    start: str | date | int | None = None, end: str | date | int | None = None
) -> str:
    """
    This function builds the ``date`` parameter (``YYYYMMDD:YYYYMMDD``) from two bounds.

    Both bounds are inclusive periods. A start given as a year, quarter or
    month counts from its first day (``2024`` is 2024-01-01); an end given so
    covers the whole period, through its last day (``2024`` is 2024-12-31,
    ``2024-Q2`` and ``2024-06`` are 2024-06-30). A day is that day. An open
    bound stays empty, so ``date_range()`` is ``":"``, the whole series.

    Args:
        start (str | date | int | None): First period, or ``None``.
        end (str | date | int | None): Last period, or ``None``.

    Returns:
        str: The parameter value, such as ``20240101:20241231``.

    Raises:
        ValueError: If a bound cannot be parsed, or ``start`` is after ``end``.
    """
    first = _first_day(start) if start is not None else None
    last = _last_day(end) if end is not None else None
    if first is not None and last is not None and first > last:
        msg = f"start={start!r} is after end={end!r}."
        raise ValueError(msg)
    left = first.strftime("%Y%m%d") if first is not None else ""
    right = last.strftime("%Y%m%d") if last is not None else ""
    return f"{left}:{right}"


def _first_day(value: str | date | int) -> pd.Timestamp:
    """
    This function returns the first day of a period bound.

    Args:
        value (str | date | int): A year, quarter, month, day or date.

    Returns:
        pd.Timestamp: The period's first day.
    """
    return period_start(str(value)).normalize()


def _last_day(value: str | date | int) -> pd.Timestamp:
    """
    This function returns the last day of a period bound (inclusive).

    Args:
        value (str | date | int): A year, quarter, month, day or date.

    Returns:
        pd.Timestamp: The period's last day; a day bound is that day.
    """
    label = str(value)
    start, after = period_start(label), period_end(label)
    # A year, quarter or month ends just before the next one starts.
    return (after - pd.Timedelta(days=1)) if after > start else after.normalize()
