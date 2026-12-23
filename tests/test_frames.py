"""This module tests the frame builders (``ine_es.frames``): default and tidy shapes."""

from __future__ import annotations  # For postponed evaluation of annotations

import pytest  # For approximate comparisons and expected errors

from ine_es.frames import observations_frame, to_tidy  # For the builders under test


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
