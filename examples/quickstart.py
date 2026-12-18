"""
This module is a minimal example: Spain's CPI annual rate, with its yearly average.

Run with::

    uv run python examples/quickstart.py
"""

from __future__ import annotations  # For postponed evaluation of annotations

from ine_es import INEClient  # For the client that fetches the CPI series

SERIES = "IPC251856"  # CPI, national, overall index, annual rate (base 2021)


def main() -> None:
    """This function fetches the series since 2020 and prints one yearly average."""
    ine = INEClient(lang="EN")
    info = ine.series_info(SERIES)
    print(f"{info.name} ({info.periodicity}, {info.unit})")

    df = ine.series(SERIES, start="2020")
    print(df.groupby(df["date"].dt.year)["value"].mean().round(1))


if __name__ == "__main__":
    main()
