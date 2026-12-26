"""
This module handles INE dates and period bounds: ``Fecha`` epochs and the ``date`` parameter.

Pure helpers, with no HTTP.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For imports needed only by the type checker
from zoneinfo import ZoneInfo  # For Madrid's exact offset from UTC

import pandas as pd  # For the epoch series and timestamps
from wrapkit.frames import period_end, period_start  # For the period bounds of a label

if TYPE_CHECKING:
    from datetime import date  # For the date bound type hints


# INE's dates are midnight, Madrid time.
_TZ = "Europe/Madrid"


# First month of INE's period ids (``FK_Periodo``): 1-12 are the months, 19-22
# the quarters, 26 and 27 the half-years and 28 the year.
_FIRST_MONTH = {month: month for month in range(1, 13)} | {
    19: 1,
    20: 4,
    21: 7,
    22: 10,
    26: 1,
    27: 7,
    28: 1,
}


# INE's period ids of the ISO weeks: 29 is week 1, 81 week 53.
_WEEKS = range(29, 82)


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
    epochs = pd.to_numeric(millis)
    # A missing epoch goes in as zero and is emptied afterwards: with one, pandas 2
    # raises FloatingPointError now and then, as it reads memory it never set.
    stamps = pd.to_datetime(epochs.fillna(0), unit="ms", utc=True).mask(epochs.isna())
    # Given the name alone, pandas 2 rounds the offset before 1901, 14 minutes and
    # 44 seconds, to whole minutes: midnight would fall on the previous day.
    local = stamps.dt.tz_convert(ZoneInfo(_TZ)).dt.tz_localize(None)
    return local.astype("datetime64[ns]")


def period_dates(years: pd.Series, period_ids: pd.Series) -> pd.Series:
    """
    This function dates observations from INE's year and period id, without ``Fecha``.

    INE sends no ``Fecha`` where the epoch would be negative, that is, for
    observations before February 1970. The dates are those INE gives later
    periods: the first day of a month, quarter, half-year or year, and the
    Thursday of a week.

    Args:
        years (pd.Series): INE's years (``Anyo``).
        period_ids (pd.Series): INE's period ids (``FK_Periodo``).

    Returns:
        pd.Series: ``datetime64[ns]`` values; ``NaT`` where the year or the
        period id is missing or the period id is not a known one.
    """
    dates = [
        _period_date(int(year), int(period))
        if pd.notna(year) and pd.notna(period)
        else None
        for year, period in zip(years, period_ids, strict=True)
    ]
    return pd.Series(dates, index=years.index, dtype="datetime64[ns]")


def _period_date(year: int, period_id: int) -> pd.Timestamp | None:
    """
    This function returns the date INE gives a period.

    Args:
        year (int): The year (``Anyo``).
        period_id (int): The period id (``FK_Periodo``).

    Returns:
        pd.Timestamp | None: The date; ``None`` for an unknown period id.
    """
    if period_id in _WEEKS:
        return pd.Timestamp.fromisocalendar(year, period_id - 28, 4)
    month = _FIRST_MONTH.get(period_id)
    return None if month is None else pd.Timestamp(year, month, 1)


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
