"""This module tests the parsing helpers (``ine_es.parsing``): text, filters, codes, records."""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pytest  # For parametrising and expected errors

from ine_es import fold, is_table_id  # For the public text helpers under test
from ine_es.parsing import _codes, records_frame, tv_params  # For parsers under test

if TYPE_CHECKING:
    from ine_es.parsing import Filters  # For the filters type hint


def test_fold_drops_accents_and_case() -> None:
    """This function checks that accents and case do not matter when searching."""
    assert fold("Índice de Precios de Consumo") == "indice de precios de consumo"
    assert fold(25) == "25"


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        (None, []),
        ({762: 304092}, ["762:304092"]),
        ({3: [74, 84], "70": "9008"}, ["3:74", "3:84", "70:9008"]),
        ("762:304092, 3:74", ["762:304092", "3:74"]),
        (["762:304092", " 3: "], ["762:304092", "3:"]),
        ([""], []),
    ],
)
def test_tv_params(filters: Filters, expected: list[str]) -> None:
    """This function checks that filters become ``variable:value`` texts, one per ``tv`` parameter."""
    assert tv_params(filters) == expected


@pytest.mark.parametrize("filters", [{3: []}, "762", ":74", "a:1,b"])
def test_tv_params_rejects_bad_pairs(filters: Filters) -> None:
    """This function checks that a pair without a variable or a colon, or an empty list, is refused."""
    with pytest.raises(ValueError, match="filter"):
        tv_params(filters)


def test_codes() -> None:
    """This function checks that codes come one by one, comma-separated or as a list, and that none is an error."""
    assert _codes("IPC1, IPC2,") == ["IPC1", "IPC2"]
    assert _codes(("A", " B ")) == ["A", "B"]
    with pytest.raises(ValueError, match="at least one series code"):
        _codes(" , ")


def test_is_table_id() -> None:
    """This function checks that digits only is a table id; anything else is a series code."""
    assert is_table_id(50902)
    assert is_table_id(" 50902 ")
    assert not is_table_id("IPC251856")


def test_records_frame_renames_and_cleans() -> None:
    """This function checks that known fields get English names, text is stripped, "null" is missing."""
    frame = records_frame(
        [
            {"Id": 1, "Nombre": " CPI ", "FechaRef_fin": "null", "T3_Variable": "x"},
            "not a record",
        ]
    )
    assert list(frame.columns) == ["id", "name", "reference_end", "t3_variable"]
    assert frame.loc[0, "name"] == "CPI"
    assert frame.loc[0, "reference_end"] is None
