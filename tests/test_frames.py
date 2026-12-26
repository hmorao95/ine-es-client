"""This module tests the frame builders (``ine_es.frames``): default and tidy shapes."""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For decoding the recorded answers

import pandas as pd  # For the expected dates
import pytest  # For approximate comparisons and expected errors

from ine_es.frames import observations_frame, to_tidy  # For the builders under test
from tests.conftest import FIXTURES, fixture_text  # For INE's recorded dates


def test_secret_value_is_dropped_and_missing_flags_default() -> None:
    """This function checks that a number sent with ``Secreto`` true is dropped; no flag means not secret."""
    frame = observations_frame(
        [
            {
                "COD": "X1",
                "Nombre": "x",
                "Data": [
                    {"Fecha": 1704063600000, "Valor": 5.0, "Secreto": True},
                    {"Fecha": 1706742000000, "Valor": None, "Secreto": None},
                ],
            },
            {
                "COD": "X2",
                "Nombre": "y",
                "Data": [{"Fecha": 1704063600000, "Valor": 1}],
            },
            {"COD": "X3", "Data": []},
            {"COD": "X4", "Data": [{"Fecha": 1704063600000}]},
        ]
    )
    assert list(frame["series"]) == ["X1", "X1", "X2", "X4"]
    assert list(frame["secret"]) == [True, False, False, False]
    assert frame["value"].isna().tolist() == [True, True, False, True]
    assert frame["unit"].isna().all()


def test_observations_without_dates_are_refused() -> None:
    """This function checks that a table without ``Fecha`` raises an error naming the series and period."""
    row = {"NombrePeriodo": "2025 (p)", "Valor": 1.5, "Secreto": False}
    with pytest.raises(ValueError, match=r"Fecha.*'Biomasa'.*'2025 \(p\)'"):
        observations_frame([{"Nombre": "Biomasa", "Data": [row]}])


@pytest.mark.parametrize(
    ("year", "period_id", "expected"),
    [
        (1941, 1, "1941-01-01"),
        (1970, 1, "1970-01-01"),
        (1969, 12, "1969-12-01"),
        (1969, 19, "1969-01-01"),  # first quarter
        (1969, 22, "1969-10-01"),  # last quarter
        (1969, 26, "1969-01-01"),  # first half-year
        (1969, 27, "1969-07-01"),  # second half-year
        (1857, 28, "1857-01-01"),  # year, when Madrid's offset was no whole hour
        (1970, 29, "1970-01-01"),  # week 1: its Thursday
        (1968, 30, "1968-01-11"),  # week 2: its Thursday
    ],
)
def test_rows_without_fecha_are_dated_by_year_and_period(
    year: int, period_id: int, expected: str
) -> None:
    """This function checks the date of rows before February 1970, which INE sends without ``Fecha``."""
    row = {"FK_Periodo": period_id, "Anyo": year, "Valor": 1.0, "Secreto": False}
    frame = observations_frame([{"COD": "X1", "Data": [row]}])
    assert list(frame["date"]) == [pd.Timestamp(expected)]
    assert frame["date"].dtype == "datetime64[ns]"


def test_rows_with_and_without_fecha_are_sorted_together() -> None:
    """This function checks that a series crossing 1970 is dated throughout and comes oldest first."""
    data = [
        {"Fecha": 2674800000, "FK_Periodo": 2, "Anyo": 1970, "Valor": 3.0},
        {"FK_Periodo": 1, "Anyo": 1970, "Valor": 2.0},
        {"Fecha": None, "FK_Periodo": 12, "Anyo": 1969, "Valor": 1.0},
    ]
    frame = observations_frame([{"COD": "X1", "Data": data}])
    assert [str(d.date()) for d in frame["date"]] == [
        "1969-12-01",
        "1970-01-01",
        "1970-02-01",
    ]
    assert list(frame["value"]) == [1.0, 2.0, 3.0]
    assert list(to_tidy(frame)["date"]) == list(frame["date"])


@pytest.mark.parametrize("name", sorted(p.name for p in FIXTURES.glob("datos_*.json")))
def test_built_dates_agree_with_fecha(name: str) -> None:
    """This function checks year and period against INE's own dates: without ``Fecha`` nothing moves."""
    payload = json.loads(fixture_text(name))
    nodes = payload if isinstance(payload, list) else [payload]
    dated = observations_frame(nodes)
    for node in nodes:
        for row in node["Data"]:
            del row["Fecha"]
    pd.testing.assert_frame_equal(observations_frame(nodes), dated)


def test_undated_row_of_an_unknown_period_is_refused() -> None:
    """This function checks that a row that cannot be dated is an error, not a row without a date."""
    data = [
        {"Fecha": 2674800000, "FK_Periodo": 2, "Anyo": 1970, "Valor": 2.0},
        {"FK_Periodo": 900, "Anyo": 1969, "Valor": 1.0},
    ]
    with pytest.raises(ValueError, match=r"'Births', year 1969, period 900, .*raw"):
        observations_frame([{"COD": "X1", "Nombre": "Births", "Data": data}])
    # Before 21 September 1677 a date does not fit the column: an error too.
    with pytest.raises(ValueError, match="1600"):
        observations_frame(
            [{"COD": "X1", "Data": [{"FK_Periodo": 28, "Anyo": 1600, "Valor": 1.0}]}]
        )


def test_scale_in_tidy_unit() -> None:
    """This function checks that a scaled series keeps its values; the tidy unit names the scale."""
    frame = observations_frame(
        [
            {
                "COD": "EPA1",
                "Nombre": "Employed persons",
                "Unidad": {"Nombre": "Persons"},
                "Escala": {"Nombre": "Thousands", "Factor": "1E3"},
                "Data": [{"Fecha": 1704063600000, "Valor": 21000.5}],
            }
        ]
    )
    assert frame.loc[0, "scale_factor"] == pytest.approx(1000.0)
    assert frame.loc[0, "value"] == pytest.approx(21000.5)
    tidy = to_tidy(frame)
    assert tidy.loc[0, "unit"] == "Persons (Thousands)"
