"""Tests of the client (``ine_es.client``) against recorded INE answers.

The default run never touches the network: :class:`tests.conftest.FakeSession`
serves real answers recorded from ``servicios.ine.es``. One optional test runs
against the real API; it is marked ``live`` and deselected by default
(``uv run pytest -m live``).
"""

from __future__ import annotations

import json
from datetime import date
from typing import TYPE_CHECKING

import pandas as pd
import polars as pl
import pytest
import requests
from wrapkit.cache import DEFAULT_CACHE_DIR
from wrapkit.http import RateLimitError

from ine_es import (
    DEFAULT_LANG,
    RATE_LIMIT,
    INEClient,
    Operation,
    SeriesInfo,
    date_range,
    epoch_to_madrid,
    fold,
    is_table_id,
)
from ine_es.client import (
    _USER_AGENT,
    _as_dict,
    _codes,
    _lang,
    _pairs,
    observations_frame,
    records_frame,
    to_tidy,
    tv_params,
)
from tests.conftest import FakeResponse, fixture_json

if TYPE_CHECKING:
    from pathlib import Path

    from ine_es.client import Filters
    from tests.conftest import FakeSession

# The dates of the three monthly observations in datos_serie_ipc_*.json.
IPC_DATES = pd.to_datetime(["2025-10-01", "2025-11-01", "2025-12-01"])


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def test_fold_drops_accents_and_case() -> None:
    """Accents and case do not matter when searching."""
    assert fold("Índice de Precios de Consumo") == "indice de precios de consumo"
    assert fold(25) == "25"


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (None, None, ":"),
        ("2024", None, "20240101:"),
        (None, "2024", ":20241231"),
        ("2024-Q2", "2024-Q2", "20240401:20240630"),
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
    """Both bounds are inclusive periods; an end covers its whole period."""
    assert date_range(start, end) == expected


def test_date_range_rejects_reversed_and_bad_bounds() -> None:
    """A start after the end, or text that is no period, is an error."""
    with pytest.raises(ValueError, match="is after"):
        date_range("2025", "2024")
    with pytest.raises(ValueError, match="Cannot parse"):
        date_range("soon")


def test_epoch_to_madrid_is_local_midnight() -> None:
    """INE's epochs are Madrid midnight: in winter, summer and before 1940."""
    millis = pd.Series([1761951600000, 1688162400000, -946771200000, None])
    out = epoch_to_madrid(millis)
    assert list(out[:3]) == [
        pd.Timestamp("2025-11-01"),
        pd.Timestamp("2023-07-01"),
        pd.Timestamp("1940-01-01"),
    ]
    assert pd.isna(out[3])
    assert out.dtype == "datetime64[ns]"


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
    """Filters become ``variable:value`` texts, one per ``tv`` parameter."""
    assert tv_params(filters) == expected


@pytest.mark.parametrize("filters", [{3: []}, "762", ":74", "a:1,b"])
def test_tv_params_rejects_bad_pairs(filters: Filters) -> None:
    """A pair without a variable or a colon, or an empty list, is refused."""
    with pytest.raises(ValueError, match="filter"):
        tv_params(filters)


def test_codes() -> None:
    """Codes come one by one, comma-separated or as a list; none is an error."""
    assert _codes("IPC1, IPC2,") == ["IPC1", "IPC2"]
    assert _codes(("A", " B ")) == ["A", "B"]
    with pytest.raises(ValueError, match="at least one series code"):
        _codes(" , ")


def test_is_table_id() -> None:
    """Digits only is a table id; anything else is a series code."""
    assert is_table_id(50902)
    assert is_table_id(" 50902 ")
    assert not is_table_id("IPC251856")


def test_lang() -> None:
    """The language is checked and upper-cased."""
    assert _lang("en") == "EN"
    assert DEFAULT_LANG == "ES"
    with pytest.raises(ValueError, match="lang must be ES or EN"):
        _lang("PT")
    with pytest.raises(ValueError, match="lang must be ES or EN"):
        INEClient("FR")


def test_pairs_drop_none_and_repeat_lists() -> None:
    """``None`` is dropped; a list repeats the parameter name."""
    assert _pairs({"a": None, "tv": ["1:2", "3:4"], "nult": 3}) == [
        ("tv", "1:2"),
        ("tv", "3:4"),
        ("nult", "3"),
    ]
    assert _pairs(None) == []


def test_records_frame_renames_and_cleans() -> None:
    """Known fields get English names, text is stripped, "null" is missing."""
    frame = records_frame(
        [
            {"Id": 1, "Nombre": " CPI ", "FechaRef_fin": "null", "T3_Variable": "x"},
            "not a record",
        ]
    )
    assert list(frame.columns) == ["id", "name", "reference_end", "t3_variable"]
    assert frame.loc[0, "name"] == "CPI"
    assert frame.loc[0, "reference_end"] is None


def test_as_dict_unwraps_and_rejects() -> None:
    """A list of one object is unwrapped; anything else is a ValueError."""
    assert _as_dict([{"a": 1}], "X") == {"a": 1}
    with pytest.raises(ValueError, match="holds no object"):
        _as_dict(["text"], "X")


# --------------------------------------------------------------------------- #
# Series data
# --------------------------------------------------------------------------- #


def test_series_default_shape(client: INEClient, session: FakeSession) -> None:
    """One request, the whole range, units inline, dates on the period start."""
    df = client.series("IPC251856")
    assert session.paths == ["EN/DATOS_SERIE/IPC251856"]
    assert session.params() == [("det", "1"), ("date", ":")]
    assert list(df.columns) == [
        "series",
        "series_name",
        "date",
        "year",
        "period_id",
        "data_type_id",
        "value",
        "secret",
        "unit",
        "scale",
        "scale_factor",
    ]
    assert list(df["date"]) == list(IPC_DATES)
    assert list(df["value"]) == [3.1, 3.0, 2.9]
    assert list(df["period_id"]) == [10, 11, 12]
    assert set(df["unit"]) == {"Rates"}
    assert df["scale"].isna().all()
    assert set(df["scale_factor"]) == {1.0}
    assert not df["secret"].any()
    assert df.loc[0, "series_name"] == "National. Overall index. Annual change."
    assert str(df["date"].dtype) == "datetime64[ns]"


def test_series_language_per_call(client: INEClient, session: FakeSession) -> None:
    """``lang`` per call changes the path and the labels."""
    df = client.series("IPC251856", lang="es")
    assert session.paths == ["ES/DATOS_SERIE/IPC251856"]
    assert df.loc[0, "unit"] == "Tasas"
    assert str(df.loc[0, "series_name"]).startswith("Nacional")


def test_series_window_and_last_n(client: INEClient, session: FakeSession) -> None:
    """Bounds become ``date``; ``last_n`` becomes ``nult`` and excludes them."""
    client.series("IPC251856", start="2025-10", end=2025)
    assert ("date", "20251001:20251231") in session.params()
    client.series("IPC251856", last_n=3)
    assert session.params() == [("det", "1"), ("nult", "3")]
    with pytest.raises(ValueError, match="cannot be combined"):
        client.series("IPC251856", last_n=3, start="2020")
    with pytest.raises(ValueError, match="1 or more"):
        client.series("IPC251856", last_n=0)


def test_series_several_codes(client: INEClient, session: FakeSession) -> None:
    """Several codes: one request each, rows grouped by series in that order."""
    df = client.series("EPA86913,IPC251856")
    assert session.paths == ["EN/DATOS_SERIE/EPA86913", "EN/DATOS_SERIE/IPC251856"]
    assert list(df["series"].unique()) == ["EPA86913", "IPC251856"]


def test_quarterly_dates(client: INEClient) -> None:
    """Quarters start on January, April, July and October."""
    df = client.series("EPA86913")
    assert list(df["date"]) == list(
        pd.to_datetime(["2023-01-01", "2023-04-01", "2023-07-01", "2023-10-01"])
    )
    assert list(df["period_id"]) == [19, 20, 21, 22]


def test_secret_cells_keep_their_row(client: INEClient) -> None:
    """A confidential cell: value NaN, ``secret`` True; provisional data type."""
    df = client.series("EOT753")
    assert list(df["secret"]) == [False, False, True]
    assert pd.isna(df.loc[2, "value"])
    assert df.loc[0, "value"] == pytest.approx(11364.0)
    assert set(df["data_type_id"]) == {2}
    tidy = client.series("EOT753", tidy=True)
    assert len(tidy) == 3
    assert pd.isna(tidy.loc[2, "value"])


def test_secret_value_is_dropped_and_missing_flags_default() -> None:
    """A number sent with ``Secreto`` true is dropped; no flag means not secret."""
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


def test_scale_in_tidy_unit() -> None:
    """A scaled series keeps its values; the tidy unit names the scale."""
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


def test_series_tidy(client: INEClient) -> None:
    """The tidy shape: date, series, name, value, unit."""
    df = client.series("IPC251856", tidy=True)
    assert list(df.columns) == ["date", "series", "series_name", "value", "unit"]
    assert list(df["date"]) == list(IPC_DATES)
    assert set(df["unit"]) == {"Rates"}


def test_empty_answers(client: INEClient, session: FakeSession) -> None:
    """No observations: empty frames with the right columns and types."""
    session.overrides["DATOS_SERIE/NONE1"] = json.dumps(
        {"COD": "NONE1", "Nombre": "x", "Data": []}
    )
    df = client.series("NONE1")
    assert df.empty
    assert "secret" in df.columns
    assert str(df["date"].dtype) == "datetime64[ns]"
    tidy = client.series("NONE1", tidy=True)
    assert tidy.empty
    assert list(tidy.columns) == ["date", "series", "series_name", "value", "unit"]


# --------------------------------------------------------------------------- #
# Table data and dispatch
# --------------------------------------------------------------------------- #


def test_table_with_filters(client: INEClient, session: FakeSession) -> None:
    """Filters repeat ``tv``; rows come oldest first, series in table order."""
    df = client.table(50902, filters={762: 304092, 3: [74, 84]}, last_n=2)
    assert session.paths == ["EN/DATOS_TABLA/50902"]
    assert session.params() == [
        ("det", "1"),
        ("nult", "2"),
        ("tv", "762:304092"),
        ("tv", "3:74"),
        ("tv", "3:84"),
    ]
    assert list(df["series"].unique()) == [
        "IPC251852",
        "IPC251855",
        "IPC251856",
        "IPC251858",
    ]
    first = df[df["series"] == "IPC251852"]
    assert list(first["date"]) == list(pd.to_datetime(["2025-11-01", "2025-12-01"]))
    assert list(first["value"]) == [119.532, 119.942]
    assert first["unit"].iloc[0] == "Index"


def test_table_tidy_sorted(client: INEClient) -> None:
    """The tidy table is sorted by series, then date."""
    df = client.table("50902", tidy=True)
    assert len(df) == 8
    assert df["series"].is_monotonic_increasing


def test_data_dispatches(client: INEClient, session: FakeSession) -> None:
    """Digits are a table id; anything else is series codes."""
    client.data(50902)
    client.data("50902", filters="762:304092")
    client.data(["IPC251856"])
    assert session.paths == [
        "EN/DATOS_TABLA/50902",
        "EN/DATOS_TABLA/50902",
        "EN/DATOS_SERIE/IPC251856",
    ]
    with pytest.raises(ValueError, match="tables only"):
        client.data("IPC251856", filters={1: 2})


def test_unknown_table_id_as_int_series(
    client: INEClient, session: FakeSession
) -> None:
    """A non-table int is passed through as a code (and INE's 500 is reported)."""
    with pytest.raises(requests.HTTPError, match="HTTP 500"):
        client._fetch(-5)
    assert session.paths == ["EN/DATOS_SERIE/-5"]


def test_as_polars(client: INEClient) -> None:
    """``as_polars`` returns polars frames from every data method."""
    assert isinstance(client.series("IPC251856", as_polars=True), pl.DataFrame)
    assert isinstance(client.table(50902, as_polars=True, tidy=True), pl.DataFrame)
    out = client.data("IPC251856", as_polars=True)
    assert isinstance(out, pl.DataFrame)
    assert out.height == 3


# --------------------------------------------------------------------------- #
# Metadata
# --------------------------------------------------------------------------- #


def test_operations_and_search(client: INEClient, session: FakeSession) -> None:
    """The operations list, filtered client-side without accents or case."""
    ops = client.operations()
    assert {"id", "ioe_code", "name", "code", "url", "description"} <= set(ops.columns)
    assert len(ops) == 3
    assert ops.loc[0, "name"] == "Harmonised Labour Cost Index"
    found = client.operations("LABOUR cost", geo=0)
    assert list(found["code"]) == ["ICLA"]
    assert ("geo", "0") in session.params()
    assert client.operations("no such thing").empty


def test_operation(client: INEClient) -> None:
    """One operation, its codes and page."""
    op = client.operation("IPC")
    assert op == Operation(
        id=25,
        code="IPC",
        ioe_code="30138",
        name="Consumer Price Index (CPI)",
        description=op.description,
        url="/dyngs/INEbase/en/operacion.htm?c=Estadistica_C&cid=1254736176802&idp=1254735976607",
    )
    assert op.description is not None
    assert op.description.startswith("The purpose of the Consumer Price Index")


def test_unknown_operation_is_value_error(
    client: INEClient, session: FakeSession
) -> None:
    """INE answers an unknown operation with an empty 200."""
    session.overrides["OPERACION/ZZZ"] = ""
    with pytest.raises(ValueError, match="empty answer"):
        client.operation("ZZZ")


def test_tables(client: INEClient) -> None:
    """The tables of an operation, with English column names."""
    tables = client.tables("IPC")
    assert list(tables["id"]) == [24077, 24080, 35083]
    assert {"periodicity_id", "first_year", "last_modified"} <= set(tables.columns)
    assert tables["reference_end"].isna().all()
    assert list(client.tables("IPC", search="ecoicop")["id"]) == [24080]


def test_table_structure(client: INEClient, session: FakeSession) -> None:
    """Groups, group values and the series of a table."""
    groups = client.table_groups(50913)
    assert list(groups["name"]) == [
        "Autonomous Communities and Cities",
        "ECOICOP Groups",
        "Type of data",
    ]
    values = client.table_group_values(50913, 110926)
    assert list(values["variable_id"].unique()) == [3]
    assert "EN/VALORES_GRUPOSTABLA/50913/110926" in session.paths
    series = client.table_series(50902, filters="3:74")
    assert list(series["series"]) == ["IPC251852", "IPC251855", "IPC251856"]
    assert session.params() == [("tv", "3:74")]


def test_operation_series_page(client: INEClient, session: FakeSession) -> None:
    """The series of an operation, one page per call."""
    df = client.operation_series("IPC", page=2)
    assert len(df) == 3
    assert session.params() == [("page", "2")]


def test_series_info(client: INEClient, session: FakeSession) -> None:
    """A series' description with its defining variable values."""
    info = client.series_info("IPC251856")
    assert session.params() == [("tip", "AM")]
    assert info == SeriesInfo(
        code="IPC251856",
        name="National. Overall index. Annual change.",
        operation="Consumer Price Index (CPI)",
        periodicity="Monthly",
        publication="Consumer Price Index",
        classification="Base 2021 (IPC)",
        unit="Rates",
        scale=None,
        decimals=1,
        variables={
            "Regional totals": "National",
            "ECOICOP Groups": "Overall index",
            "Index and rates": "Annual change",
        },
    )


def test_series_info_without_decimals(client: INEClient, session: FakeSession) -> None:
    """A description without ``Decimales`` gives ``decimals=None``."""
    session.overrides["SERIE/X1"] = json.dumps({"COD": "X1", "Nombre": "x"})
    info = client.series_info("X1")
    assert info.decimals is None
    assert info.variables == {}


def test_series_values_and_variables(client: INEClient, session: FakeSession) -> None:
    """Series values, variables (all or per operation) and their values."""
    assert list(client.series_values("IPC251856")["variable_id"]) == [349, 762, 3]
    codes = client.variables()["code"]
    assert codes[0] == "NAC"
    assert pd.isna(codes[1])  # INE sends "" for a variable without a code
    assert list(client.variables("IPC", search="province")["id"]) == [115]
    provinces = client.variable_values(115)
    assert "parent_ids" in provinces.columns
    assert provinces.loc[1, "parent_ids"] == [9004]
    assert len(client.variable_values(3, "IPC")) > 3
    assert session.paths[-1] == "EN/VALORES_VARIABLEOPERACION/3/IPC"


def test_reference_lists(client: INEClient) -> None:
    """Units, scales and periodicities."""
    assert client.units().loc[1, "abbreviation"] == "€"
    scales = client.scales()
    assert pd.isna(scales.loc[0, "name"])  # INE's unit scale has a blank name
    assert scales.loc[3, "factor"] == "1E3"
    periods = client.periodicities()
    assert periods.set_index("code").loc["M", "id"] == 1


def test_publications(client: INEClient, session: FakeSession) -> None:
    """Publications (all or one operation's) and their release dates."""
    assert len(client.publications()) == 3
    assert len(client.publications("IPC")) == 3
    assert session.paths[-2:] == ["EN/PUBLICACIONES", "EN/PUBLICACIONES_OPERACION/IPC"]
    dates = client.publication_dates(8)
    # 1294992000000 is 2011-01-14 08:00 UTC: 09:00 in Madrid.
    assert dates.loc[0, "date"] == pd.Timestamp("2011-01-14 09:00")


def test_publication_dates_without_dates(
    client: INEClient, session: FakeSession
) -> None:
    """A release list without ``Fecha`` is returned as it is."""
    session.overrides["PUBLICACIONFECHA_PUBLICACION/9"] = json.dumps([{"Id": 1}])
    assert list(client.publication_dates(9).columns) == ["id"]


def test_raw(client: INEClient, session: FakeSession) -> None:
    """Any function, decoded but untouched."""
    out = client.raw("datos_serie", "IPC251856", nult=3, tip="A")
    assert out == fixture_json("datos_serie_ipc_en.json")
    assert session.paths == ["EN/DATOS_SERIE/IPC251856"]
    assert session.params() == [("nult", "3"), ("tip", "A")]


# --------------------------------------------------------------------------- #
# HTTP: errors, cache, retries and the request limit
# --------------------------------------------------------------------------- #


def test_unknown_series_is_http_error(client: INEClient, session: FakeSession) -> None:
    """INE's HTML 500 page becomes a readable HTTPError, without retries."""
    with pytest.raises(requests.HTTPError, match=r"HTTP 500 for EN/DATOS_SERIE/NOPE"):
        client.series("NOPE")
    assert len(session.calls) == 1


def test_plain_text_answer_is_value_error(
    client: INEClient, session: FakeSession
) -> None:
    """An unknown function answers plain text with HTTP 200."""
    session.overrides["FOO"] = "La operación indicada no existe (FOO)"
    with pytest.raises(ValueError, match="no JSON"):
        client.raw("FOO")


def test_retries_transient_errors(client: INEClient, session: FakeSession) -> None:
    """A 503 and a 429 are retried; then the answer is used."""
    session.queue = [
        FakeResponse(503),
        FakeResponse(429, headers={"Retry-After": "2"}),
    ]
    df = client.series("IPC251856")
    assert len(df) == 3
    assert len(session.calls) == 3


def test_retries_give_up(session: FakeSession) -> None:
    """After the last retry the error status is raised."""
    client = INEClient(session=session, cache_dir=None, max_retries=1)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    session.queue = [FakeResponse(503), FakeResponse(503)]
    with pytest.raises(requests.HTTPError, match="HTTP 503"):
        client.units()
    assert len(session.calls) == 2


def test_disk_cache(session: FakeSession, tmp_path: Path) -> None:
    """A fresh answer is read from disk; ``cache_ttl=0`` always refetches."""
    cached = INEClient("EN", session=session, cache_dir=tmp_path / "c")  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    first = cached.series("IPC251856")
    second = cached.series("IPC251856")
    pd.testing.assert_frame_equal(first, second)
    assert len(session.calls) == 1
    assert len(list((tmp_path / "c").iterdir())) == 1
    stale = INEClient("EN", session=session, cache_dir=tmp_path / "c", cache_ttl=0)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    stale.series("IPC251856")
    assert len(session.calls) == 2


def test_no_cache_by_default(session: FakeSession) -> None:
    """Without ``cache_dir`` nothing is cached."""
    client = INEClient(session=session)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    assert client.cache.directory is None


def test_default_cache_dir_is_under_home(session: FakeSession) -> None:
    """``DEFAULT_CACHE_DIR`` opts in to ``~/.cache/ine_es`` (a temporary home here)."""
    client = INEClient(session=session, cache_dir=DEFAULT_CACHE_DIR)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    assert client.cache.directory is not None
    assert client.cache.directory.parts[-2:] == (".cache", "ine_es")


def test_errors_are_not_cached(session: FakeSession, tmp_path: Path) -> None:
    """Only good answers are stored."""
    client = INEClient(session=session, cache_dir=tmp_path)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    session.overrides["OPERACION/ZZZ"] = ""
    for _ in range(2):
        with pytest.raises(ValueError, match="empty"):
            client.operation("ZZZ")
    assert len(session.calls) == 2


def test_user_agent_on_own_session() -> None:
    """A session the client makes names this package."""
    client = INEClient(cache_dir=None)
    assert client.session.headers["User-Agent"] == _USER_AGENT
    assert "ine-es-client" in _USER_AGENT


class _Clock:
    """A fake clock: ``time.sleep`` moves ``time.monotonic`` and is logged."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace the clock (shared by the client and wrapkit)."""
        self.now = 100.0
        self.sleeps: list[float] = []
        monkeypatch.setattr("ine_es.client.time.monotonic", lambda: self.now)
        monkeypatch.setattr("ine_es.client.time.sleep", self.sleep)

    def sleep(self, seconds: float) -> None:
        """Advance the clock and log the pause."""
        self.sleeps.append(seconds)
        self.now += max(seconds, 0.0)


def test_rate_limit_is_polite_default() -> None:
    """No published limit: two requests per second, said so in the source."""
    assert RATE_LIMIT.interval == pytest.approx(0.5)
    assert "no published limit" in RATE_LIMIT.source


def test_throttle_spaces_requests(
    monkeypatch: pytest.MonkeyPatch, session: FakeSession
) -> None:
    """Requests are spaced 0.5 s apart, across clients of the process."""
    clock = _Clock(monkeypatch)
    one = INEClient(session=session, cache_dir=None)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    two = INEClient(session=session, cache_dir=None)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    one.units()
    clock.now += 0.2
    two.units()
    assert clock.sleeps == pytest.approx([0.3])


def test_slower_rate_allowed_faster_refused(
    monkeypatch: pytest.MonkeyPatch, session: FakeSession
) -> None:
    """``requests_per_second`` may only slow the client down."""
    clock = _Clock(monkeypatch)
    slow = INEClient(session=session, cache_dir=None, requests_per_second=0.5)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    slow.units()
    slow.units()
    assert clock.sleeps == pytest.approx([2.0])
    with pytest.raises(RateLimitError, match="exceeds the provider's limit"):
        INEClient(requests_per_second=10)


def test_retry_waits_for_the_throttle(
    monkeypatch: pytest.MonkeyPatch, session: FakeSession
) -> None:
    """A retry waits for its backoff and the request spacing."""
    clock = _Clock(monkeypatch)
    client = INEClient(session=session, cache_dir=None, backoff=0.0)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    session.queue = [FakeResponse(502)]
    client.units()
    assert clock.sleeps == pytest.approx([0.0, 0.5])


# --------------------------------------------------------------------------- #
# Files and incremental updates
# --------------------------------------------------------------------------- #


def test_writers(client: INEClient, tmp_path: Path) -> None:
    """CSV, Excel, Parquet and JSON go through wrapkit's writer."""
    csv = client.to_csv(tmp_path / "a.csv", "IPC251856")
    assert pd.read_csv(csv)["value"].tolist() == [3.1, 3.0, 2.9]
    xlsx = client.to_excel(tmp_path / "a.xlsx", "IPC251856", tidy=True)
    assert pd.read_excel(xlsx, sheet_name="data")["unit"].tolist() == ["Rates"] * 3
    parquet = client.to_parquet(tmp_path / "a.parquet", 50902, filters="762:304092")
    assert len(pd.read_parquet(parquet)) == 8
    js = client.to_json(tmp_path / "a.json", "EOT753")
    records = json.loads(js.read_text("utf-8"))
    assert records[2]["secret"] is True
    assert records[2]["value"] is None
    by_ext = client.write(tmp_path / "b.parquet", "IPC251856")
    assert len(pd.read_parquet(by_ext)) == 3
    with pytest.raises(ValueError, match="fmt must be one of"):
        client.write(tmp_path / "x", "IPC251856", "xml")  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]


def _revise(session: FakeSession, value: float, *, extra: bool = False) -> None:
    """Serve IPC251856 with its last value revised (and one more month)."""
    payload = fixture_json("datos_serie_ipc_en.json")
    payload["Data"][-1]["Valor"] = value
    if extra:
        payload["Data"].append(
            {
                "Fecha": 1767222000000,  # 2026-01-01, Madrid
                "FK_TipoDato": 1,
                "FK_Periodo": 1,
                "Anyo": 2026,
                "Valor": 2.4,
                "Secreto": False,
            }
        )
    session.overrides["DATOS_SERIE/IPC251856"] = json.dumps(payload)


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv(
    client: INEClient, session: FakeSession, tmp_path: Path, tidy: bool
) -> None:
    """First run writes; a rerun changes nothing; revisions are upserted."""
    path = tmp_path / "ipc.csv"
    first = client.update_csv(path, "IPC251856", tidy=tidy)
    assert len(first) == 3
    stamp = path.stat().st_mtime_ns
    assert client.update_csv(path, "IPC251856", tidy=tidy).empty
    assert path.stat().st_mtime_ns == stamp
    _revise(session, 3.3, extra=True)
    changed = client.update_csv(path, "IPC251856", tidy=tidy)
    assert list(changed["value"]) == [3.3, 2.4]
    stored = pd.read_csv(path)
    assert stored["value"].tolist() == [3.1, 3.0, 3.3, 2.4]
    assert stored["date"].tolist() == [
        "2025-10-01",
        "2025-11-01",
        "2025-12-01",
        "2026-01-01",
    ]


def test_update_csv_keeps_secret_flags(client: INEClient, tmp_path: Path) -> None:
    """Booleans and ids read back from the CSV do not look like revisions."""
    path = tmp_path / "eot.csv"
    client.update_csv(path, "EOT753")
    assert client.update_csv(path, "EOT753").empty


def test_update_csv_without_data(
    client: INEClient, session: FakeSession, tmp_path: Path
) -> None:
    """An empty first fetch creates no file."""
    session.overrides["DATOS_SERIE/NONE1"] = json.dumps({"COD": "NONE1", "Data": []})
    path = tmp_path / "none.csv"
    assert client.update_csv(path, "NONE1").empty
    assert not path.exists()


def test_new_observations(client: INEClient, session: FakeSession) -> None:
    """Only new rows, plus revised ones unless turned off."""
    old = client.series("IPC251856")
    assert client.new_observations(old, "IPC251856").empty
    _revise(session, 3.3, extra=True)
    new = client.new_observations(old, "IPC251856")
    assert list(new["value"]) == [3.3, 2.4]
    only_new = client.new_observations(old, "IPC251856", include_revisions=False)
    assert list(only_new["value"]) == [2.4]


def test_new_observations_from_csv(
    client: INEClient, session: FakeSession, tmp_path: Path
) -> None:
    """A CSV path works as the earlier extract; a missing one is empty."""
    path = client.to_csv(tmp_path / "old.csv", "IPC251856", tidy=True)
    _revise(session, 2.9, extra=True)
    new = client.new_observations(path, "IPC251856", tidy=True)
    assert list(new["date"]) == [pd.Timestamp("2026-01-01")]
    assert len(client.new_observations(tmp_path / "missing.csv", "IPC251856")) == 4


# --------------------------------------------------------------------------- #
# Live API (deselected by default; run with -m live)
# --------------------------------------------------------------------------- #


@pytest.mark.live
def test_live_cpi() -> None:
    """The CPI annual change: a year of monthly data, dated on the 1st."""
    client = INEClient("EN", cache_dir=None)
    df = client.series("IPC251856", start="2024", end="2024")
    assert len(df) == 12
    assert list(df["date"].dt.day.unique()) == [1]
    assert df["date"].min() == pd.Timestamp("2024-01-01")
    assert client.operation("IPC").id == 25
