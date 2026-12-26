"""
This module tests the client (``ine_es.client``) against recorded INE answers.

The default run never touches the network: :class:`tests.conftest.FakeSession`
serves real answers recorded from ``servicios.ine.es``. One optional test runs
against the real API; it is marked ``live`` and deselected by default
(``uv run pytest -m live``).
"""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For overriding answers with JSON text
import time  # For the fake clock
from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pandas as pd  # For expected dates and frames
import polars as pl  # For checking polars results
import pytest  # For fixtures and expected errors
import requests  # For the expected HTTP errors
from wrapkit.cache import DEFAULT_CACHE_DIR  # For opting in to the default cache
from wrapkit.http import RateLimitError  # For refusing a faster request rate
from wrapkit.incremental import SchemaChangeError  # For the shape-change error

from ine_es import (
    DEFAULT_LANG,  # For the default language
    RATE_LIMIT,  # For the published request limit
    INEClient,  # For the client under test
    Operation,  # For the expected operation record
    SeriesInfo,  # For the expected series record
)
from ine_es.client import (
    _as_dict,  # For unwrapping one-object answers
    _lang,  # For checking languages
    _pairs,  # For the query parameter pairs
)
from tests.conftest import (
    FakeResponse,  # For queued answers
    FakeSession,  # For the fake INE web service
    fixture_json,  # For the recorded answers
)

if TYPE_CHECKING:
    from pathlib import Path  # For the tmp_path type hints

# The dates of the three monthly observations in datos_serie_ipc_*.json.
IPC_DATES = pd.to_datetime(["2025-10-01", "2025-11-01", "2025-12-01"])


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def test_lang() -> None:
    """This function checks that the language is checked and upper-cased."""
    assert _lang("en") == "EN"
    assert DEFAULT_LANG == "ES"
    with pytest.raises(ValueError, match="lang must be ES or EN"):
        _lang("PT")
    with pytest.raises(ValueError, match="lang must be ES or EN"):
        INEClient("FR")


def test_pairs_drop_none_and_repeat_lists() -> None:
    """This function checks that ``None`` is dropped; a list repeats the parameter name."""
    assert _pairs({"a": None, "tv": ["1:2", "3:4"], "nult": 3}) == [
        ("tv", "1:2"),
        ("tv", "3:4"),
        ("nult", "3"),
    ]
    assert _pairs(None) == []


def test_as_dict_unwraps_and_rejects() -> None:
    """This function checks that a list of one object is unwrapped; anything else is a ValueError."""
    assert _as_dict([{"a": 1}], "X") == {"a": 1}
    with pytest.raises(ValueError, match="holds no object"):
        _as_dict(["text"], "X")


# --------------------------------------------------------------------------- #
# Series data
# --------------------------------------------------------------------------- #


def test_series_default_shape(client: INEClient, session: FakeSession) -> None:
    """This function checks that a series takes one request for the whole range, with units inline and dates on the period start."""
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
    """This function checks that ``lang`` per call changes the path and the labels."""
    df = client.series("IPC251856", lang="es")
    assert session.paths == ["ES/DATOS_SERIE/IPC251856"]
    assert df.loc[0, "unit"] == "Tasas"
    assert str(df.loc[0, "series_name"]).startswith("Nacional")


def test_series_window_and_last_n(client: INEClient, session: FakeSession) -> None:
    """This function checks that bounds become ``date``; ``last_n`` becomes ``nult`` and excludes them."""
    client.series("IPC251856", start="2025-10", end=2025)
    assert ("date", "20251001:20251231") in session.params()
    client.series("IPC251856", last_n=3)
    assert session.params() == [("det", "1"), ("nult", "3")]
    with pytest.raises(ValueError, match="cannot be combined"):
        client.series("IPC251856", last_n=3, start="2020")
    with pytest.raises(ValueError, match="1 or more"):
        client.series("IPC251856", last_n=0)


def test_series_several_codes(client: INEClient, session: FakeSession) -> None:
    """This function checks that several codes take one request each, with rows grouped by series in that order."""
    df = client.series("EPA86913,IPC251856")
    assert session.paths == ["EN/DATOS_SERIE/EPA86913", "EN/DATOS_SERIE/IPC251856"]
    assert list(df["series"].unique()) == ["EPA86913", "IPC251856"]


def test_quarterly_dates(client: INEClient) -> None:
    """This function checks that quarters start on January, April, July and October."""
    df = client.series("EPA86913")
    assert list(df["date"]) == list(
        pd.to_datetime(["2023-01-01", "2023-04-01", "2023-07-01", "2023-10-01"])
    )
    assert list(df["period_id"]) == [19, 20, 21, 22]


def test_secret_cells_keep_their_row(client: INEClient) -> None:
    """This function checks that a confidential cell keeps its row: value NaN, ``secret`` True; provisional data type."""
    df = client.series("EOT753")
    assert list(df["secret"]) == [False, False, True]
    assert pd.isna(df.loc[2, "value"])
    assert df.loc[0, "value"] == pytest.approx(11364.0)
    assert set(df["data_type_id"]) == {2}
    tidy = client.series("EOT753", tidy=True)
    assert len(tidy) == 3
    assert pd.isna(tidy.loc[2, "value"])


def test_series_tidy(client: INEClient) -> None:
    """This function checks that the tidy shape is date, series, name, value, unit."""
    df = client.series("IPC251856", tidy=True)
    assert list(df.columns) == ["date", "series", "series_name", "value", "unit"]
    assert list(df["date"]) == list(IPC_DATES)
    assert set(df["unit"]) == {"Rates"}


def test_empty_answers(client: INEClient, session: FakeSession) -> None:
    """This function checks that no observations give empty frames with the right columns and types."""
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
    """This function checks that filters repeat ``tv``; rows come oldest first, series in table order."""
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
    """This function checks that the tidy table is sorted by series, then date."""
    df = client.table("50902", tidy=True)
    assert len(df) == 8
    assert df["series"].is_monotonic_increasing


def test_data_dispatches(client: INEClient, session: FakeSession) -> None:
    """This function checks that digits are a table id; anything else is series codes."""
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
    """This function checks that a non-table int is passed through as a code (and INE's 500 is reported)."""
    with pytest.raises(requests.HTTPError, match="HTTP 500"):
        client._fetch(-5)
    assert session.paths == ["EN/DATOS_SERIE/-5"]


def test_as_polars(client: INEClient) -> None:
    """This function checks that ``as_polars`` returns polars frames from every data method."""
    assert isinstance(client.series("IPC251856", as_polars=True), pl.DataFrame)
    assert isinstance(client.table(50902, as_polars=True, tidy=True), pl.DataFrame)
    out = client.data("IPC251856", as_polars=True)
    assert isinstance(out, pl.DataFrame)
    assert out.height == 3


# --------------------------------------------------------------------------- #
# Metadata
# --------------------------------------------------------------------------- #


def test_operations_and_search(client: INEClient, session: FakeSession) -> None:
    """This function checks that the operations list is filtered client-side without accents or case."""
    ops = client.operations()
    assert {"id", "ioe_code", "name", "code", "url", "description"} <= set(ops.columns)
    assert len(ops) == 3
    assert ops.loc[0, "name"] == "Harmonised Labour Cost Index"
    found = client.operations("LABOUR cost", geo=0)
    assert list(found["code"]) == ["ICLA"]
    assert ("geo", "0") in session.params()
    assert client.operations("no such thing").empty


def test_operation(client: INEClient) -> None:
    """This function checks that one operation comes with its codes and page."""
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
    """This function checks that INE answers an unknown operation with an empty 200."""
    session.overrides["OPERACION/ZZZ"] = ""
    with pytest.raises(ValueError, match="empty answer"):
        client.operation("ZZZ")


def test_tables(client: INEClient) -> None:
    """This function checks that the tables of an operation come with English column names."""
    tables = client.tables("IPC")
    assert list(tables["id"]) == [24077, 24080, 35083]
    assert {"periodicity_id", "first_year", "last_modified"} <= set(tables.columns)
    assert tables["reference_end"].isna().all()
    assert list(client.tables("IPC", search="ecoicop")["id"]) == [24080]


def test_table_structure(client: INEClient, session: FakeSession) -> None:
    """This function checks that the groups, group values and series of a table are listed."""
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
    """This function checks that the series of an operation come one page per call."""
    df = client.operation_series("IPC", page=2)
    assert len(df) == 3
    assert session.params() == [("page", "2")]


def test_series_info(client: INEClient, session: FakeSession) -> None:
    """This function checks that a series' description comes with its defining variable values."""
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
    """This function checks that a description without ``Decimales`` gives ``decimals=None``."""
    session.overrides["SERIE/X1"] = json.dumps({"COD": "X1", "Nombre": "x"})
    info = client.series_info("X1")
    assert info.decimals is None
    assert info.variables == {}


def test_series_values_and_variables(client: INEClient, session: FakeSession) -> None:
    """This function checks that series values, variables (all or per operation) and their values are listed."""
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
    """This function checks that units, scales and periodicities are listed."""
    assert client.units().loc[1, "abbreviation"] == "€"
    scales = client.scales()
    assert pd.isna(scales.loc[0, "name"])  # INE's unit scale has a blank name
    assert scales.loc[3, "factor"] == "1E3"
    periods = client.periodicities()
    assert periods.set_index("code").loc["M", "id"] == 1


def test_publications(client: INEClient, session: FakeSession) -> None:
    """This function checks that publications (all or one operation's) and their release dates are listed."""
    assert len(client.publications()) == 3
    assert len(client.publications("IPC")) == 3
    assert session.paths[-2:] == ["EN/PUBLICACIONES", "EN/PUBLICACIONES_OPERACION/IPC"]
    dates = client.publication_dates(8)
    # 1294992000000 is 2011-01-14 08:00 UTC: 09:00 in Madrid.
    assert dates.loc[0, "date"] == pd.Timestamp("2011-01-14 09:00")


def test_publication_dates_without_dates(
    client: INEClient, session: FakeSession
) -> None:
    """This function checks that a release list without ``Fecha`` is returned as it is."""
    session.overrides["PUBLICACIONFECHA_PUBLICACION/9"] = json.dumps([{"Id": 1}])
    assert list(client.publication_dates(9).columns) == ["id"]


def test_raw(client: INEClient, session: FakeSession) -> None:
    """This function checks that any function comes back decoded but untouched."""
    out = client.raw("datos_serie", "IPC251856", nult=3, tip="A")
    assert out == fixture_json("datos_serie_ipc_en.json")
    assert session.paths == ["EN/DATOS_SERIE/IPC251856"]
    assert session.params() == [("nult", "3"), ("tip", "A")]


# --------------------------------------------------------------------------- #
# HTTP: errors, cache, retries and the request limit
# --------------------------------------------------------------------------- #


def test_unknown_series_is_http_error(client: INEClient, session: FakeSession) -> None:
    """This function checks that INE's HTML 500 page becomes a readable HTTPError, without retries."""
    with pytest.raises(requests.HTTPError, match=r"HTTP 500 for EN/DATOS_SERIE/NOPE"):
        client.series("NOPE")
    assert len(session.calls) == 1


def test_plain_text_answer_is_value_error(
    client: INEClient, session: FakeSession
) -> None:
    """This function checks that an unknown function answering plain text with HTTP 200 is a ValueError."""
    session.overrides["FOO"] = "La operación indicada no existe (FOO)"
    with pytest.raises(ValueError, match="no JSON"):
        client.raw("FOO")


def test_refusal_is_value_error_and_not_cached(
    session: FakeSession, tmp_path: Path
) -> None:
    """This function checks that a declined request raises INE's message every time, whatever the function."""
    client = INEClient("EN", session=session, cache_dir=tmp_path)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    refusal = json.dumps({"status": "No puede mostrarse por restricciones de volumen"})
    session.overrides["DATOS_TABLA/30824"] = refusal
    session.overrides["UNIDADES"] = refusal
    for _ in range(2):
        with pytest.raises(ValueError, match=r"DATOS_TABLA/30824: No puede mostrarse"):
            client.table(30824)
    with pytest.raises(ValueError, match="restricciones de volumen"):
        client.units()
    assert len(session.calls) == 3


def test_retries_transient_errors(client: INEClient, session: FakeSession) -> None:
    """This function checks that a 503 and a 429 are retried; then the answer is used."""
    session.queue = [
        FakeResponse(503),
        FakeResponse(429, headers={"Retry-After": "2"}),
    ]
    df = client.series("IPC251856")
    assert len(df) == 3
    assert len(session.calls) == 3


def test_retries_give_up(session: FakeSession) -> None:
    """This function checks that after the last retry the error status is raised."""
    client = INEClient(session=session, cache_dir=None, max_retries=1)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    session.queue = [FakeResponse(503), FakeResponse(503)]
    with pytest.raises(requests.HTTPError, match="HTTP 503"):
        client.units()
    assert len(session.calls) == 2


def test_disk_cache(session: FakeSession, tmp_path: Path) -> None:
    """This function checks that a fresh answer is read from disk; ``cache_ttl=0`` always refetches."""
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
    """This function checks that without ``cache_dir`` nothing is cached."""
    client = INEClient(session=session)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    assert client.cache.directory is None
    client.units()
    client.units()
    assert len(session.calls) == 2


def test_default_cache_dir_is_under_home(session: FakeSession) -> None:
    """This function checks that ``DEFAULT_CACHE_DIR`` opts in to ``~/.cache/ine_es`` (a temporary home here)."""
    client = INEClient(session=session, cache_dir=DEFAULT_CACHE_DIR)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    assert client.cache.directory is not None
    assert client.cache.directory.parts[-2:] == (".cache", "ine_es")


def test_errors_are_not_cached(session: FakeSession, tmp_path: Path) -> None:
    """This function checks that only good answers are stored."""
    client = INEClient(session=session, cache_dir=tmp_path)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    session.overrides["OPERACION/ZZZ"] = ""
    for _ in range(2):
        with pytest.raises(ValueError, match="empty"):
            client.operation("ZZZ")
    assert len(session.calls) == 2


def test_user_agent_on_own_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that requests through a session the client makes name this package."""
    session = FakeSession()
    monkeypatch.setattr("ine_es.client.requests.Session", lambda: session)
    client = INEClient(cache_dir=None)
    assert client.session is session  # type: ignore[comparison-overlap]
    client.units()
    assert session.sent_headers == [{"User-Agent": client.user_agent}]
    assert "ine-es-client/" in client.user_agent


def test_a_callers_session_keeps_its_user_agent(session: FakeSession) -> None:
    """This function checks that a session with a User-Agent of its own keeps it (force_user_agent off)."""
    session.headers["User-Agent"] = "my-app/1.0"
    client = INEClient(session=session, cache_dir=None)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    client.units()
    assert session.sent_headers == [None]


def test_session_can_be_replaced(session: FakeSession) -> None:
    """This function checks that assigning ``session`` sends the next requests through the new one."""
    client = INEClient(cache_dir=None)
    client.session = session  # type: ignore[assignment]  # ty: ignore[invalid-assignment]
    client.units()
    assert len(session.calls) == 1


def test_timeouts(session: FakeSession) -> None:
    """This function checks that the (connect, read) pair is kept apart and sent as given."""
    default = INEClient(session=session, cache_dir=None)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    assert (default.connect_timeout, default.timeout) == (10.0, 120.0)
    default.units()
    other = INEClient(session=session, cache_dir=None, timeout=(3.0, 30.0))  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    assert (other.connect_timeout, other.timeout) == (3.0, 30.0)
    other.units()
    assert session.timeouts == [(10.0, 120.0), (3.0, 30.0)]


def test_retry_settings() -> None:
    """This function checks that ``max_retries`` and ``backoff`` shape the retry rules, 500 left out."""
    client = INEClient(cache_dir=None, max_retries=2, backoff=0.25)
    assert client.retry.max_retries == 2
    assert client.retry.backoff == pytest.approx(0.25)
    assert client.retry.statuses == frozenset({429, 502, 503, 504})
    assert 500 not in client.retry.statuses
    assert client.throttle.interval == pytest.approx(0.5)
    with pytest.raises(AttributeError):
        client.retry = client.retry  # type: ignore[misc]  # ty: ignore[invalid-assignment]


def test_repr() -> None:
    """This function checks that ``repr`` shows the language and the timeouts."""
    assert repr(INEClient("en", cache_dir=None)) == (
        "INEClient(lang='EN', timeout=120.0, connect_timeout=10.0)"
    )


def test_old_cache_entries_are_not_read(session: FakeSession, tmp_path: Path) -> None:
    """This function checks that an entry of 0.1.0 (the decoded JSON under the default key) is not read."""
    client = INEClient("EN", session=session, cache_dir=tmp_path / "c")  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    url = f"{client.base_url}/EN/UNIDADES"
    client.cache.put(url, [], {"Id": 1, "Nombre": "stale"})
    frame = client.units()
    assert len(session.calls) == 1
    assert "stale" not in frame.to_string()
    assert len(list((tmp_path / "c").iterdir())) == 2
    pd.testing.assert_frame_equal(client.units(), frame)
    assert len(session.calls) == 1


class _Clock:
    """This class is a fake clock: ``time.sleep`` moves ``time.monotonic`` and is logged."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """This method replaces the clock (shared by the client and wrapkit)."""
        self.now = 100.0
        self.sleeps: list[float] = []
        monkeypatch.setattr(time, "monotonic", lambda: self.now)
        monkeypatch.setattr(time, "sleep", self.sleep)

    def sleep(self, seconds: float) -> None:
        """This method advances the clock and logs the pause."""
        self.sleeps.append(seconds)
        self.now += max(seconds, 0.0)


def test_rate_limit_is_polite_default() -> None:
    """This function checks that with no published limit the client makes two requests per second, said so in the source."""
    assert RATE_LIMIT.interval == pytest.approx(0.5)
    assert "no published limit" in RATE_LIMIT.source


def test_throttle_spaces_requests(
    monkeypatch: pytest.MonkeyPatch, session: FakeSession
) -> None:
    """This function checks that requests are spaced 0.5 s apart, across clients of the process."""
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
    """This function checks that ``requests_per_second`` may only slow the client down."""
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
    """This function checks that a retry waits for its backoff and the request spacing."""
    clock = _Clock(monkeypatch)
    client = INEClient(session=session, cache_dir=None, backoff=0.0)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    session.queue = [FakeResponse(502)]
    client.units()
    assert clock.sleeps == pytest.approx([0.0, 0.5])


# --------------------------------------------------------------------------- #
# Files and incremental updates
# --------------------------------------------------------------------------- #


def test_writers(client: INEClient, tmp_path: Path) -> None:
    """This function checks that CSV, Excel, Parquet and JSON go through wrapkit's writer."""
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
    """This function serves IPC251856 with its last value revised (and one more month)."""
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
    """This function checks that a first run writes, a rerun changes nothing and revisions are upserted."""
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


def test_update_csv_reports_a_refusal(
    client: INEClient, session: FakeSession, tmp_path: Path
) -> None:
    """This function checks that a declined update raises and leaves the stored file as it is."""
    path = tmp_path / "ipc.csv"
    client.update_csv(path, "IPC251856")
    before = path.read_bytes()
    session.overrides["DATOS_TABLA/30824"] = json.dumps({"status": "No disponible"})
    with pytest.raises(ValueError, match="No disponible"):
        client.update_csv(path, 30824)
    assert path.read_bytes() == before


def test_update_csv_refuses_another_shape(client: INEClient, tmp_path: Path) -> None:
    """This function checks that switching ``tidy`` on a stored file raises and leaves it as it is."""
    path = tmp_path / "ipc.csv"
    client.update_csv(path, "IPC251856")
    before = path.read_bytes()
    with pytest.raises(SchemaChangeError):
        client.update_csv(path, "IPC251856", tidy=True)
    assert path.read_bytes() == before


def test_update_csv_keeps_secret_flags(client: INEClient, tmp_path: Path) -> None:
    """This function checks that booleans and ids read back from the CSV do not look like revisions."""
    path = tmp_path / "eot.csv"
    client.update_csv(path, "EOT753")
    assert client.update_csv(path, "EOT753").empty


def test_update_csv_without_data(
    client: INEClient, session: FakeSession, tmp_path: Path
) -> None:
    """This function checks that an empty first fetch creates no file."""
    session.overrides["DATOS_SERIE/NONE1"] = json.dumps({"COD": "NONE1", "Data": []})
    path = tmp_path / "none.csv"
    assert client.update_csv(path, "NONE1").empty
    assert not path.exists()


def _serve_1969(session: FakeSession) -> None:
    """This function serves a made-up monthly series from November 1969 to March 1970, as INE sends it."""
    rows = [
        {"Fecha": 5094000000, "FK_Periodo": 3, "Anyo": 1970, "Valor": 5.0},
        {"Fecha": 2674800000, "FK_Periodo": 2, "Anyo": 1970, "Valor": 4.0},
        # INE leaves Fecha out when it would be negative.
        {"FK_Periodo": 1, "Anyo": 1970, "Valor": 3.0},
        {"FK_Periodo": 12, "Anyo": 1969, "Valor": 2.0},
        {"FK_Periodo": 11, "Anyo": 1969, "Valor": 1.0},
    ]
    data = [{"FK_TipoDato": 1, "Secreto": False, **row} for row in rows]
    node = {"COD": "OLD1", "Nombre": "Old", "Data": data}
    session.overrides["DATOS_SERIE/OLD1"] = json.dumps(node)
    session.overrides["DATOS_TABLA/900001"] = json.dumps([node])


@pytest.mark.parametrize("tidy", [False, True])
@pytest.mark.parametrize("code", ["OLD1", "900001"])
def test_update_csv_keeps_every_period_before_1970(
    client: INEClient, session: FakeSession, tmp_path: Path, code: str, tidy: bool
) -> None:
    """This function checks that rows INE sends without ``Fecha`` are all stored, and once."""
    _serve_1969(session)
    path = tmp_path / "old.csv"
    assert len(client.update_csv(path, code, tidy=tidy)) == 5
    stored = pd.read_csv(path)
    assert stored["date"].tolist() == [
        "1969-11-01",
        "1969-12-01",
        "1970-01-01",
        "1970-02-01",
        "1970-03-01",
    ]
    assert stored["value"].tolist() == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert client.update_csv(path, code, tidy=tidy).empty
    assert client.new_observations(path, code, tidy=tidy).empty


@pytest.mark.parametrize("tidy", [False, True])
def test_a_file_with_undated_rows_is_refused(
    client: INEClient, session: FakeSession, tmp_path: Path, tidy: bool
) -> None:
    """This function checks that a file of 0.3.0, which kept one undated row per series, is not merged."""
    _serve_1969(session)
    path = client.to_csv(tmp_path / "old.csv", "OLD1", tidy=tidy)
    stored = pd.read_csv(path).iloc[2:]
    stored.loc[2, "date"] = None
    stored.to_csv(path, index=False)
    before = path.read_bytes()
    with pytest.raises(ValueError, match=r"without a date \(1\).*delete the file"):
        client.update_csv(path, "OLD1", tidy=tidy)
    assert path.read_bytes() == before
    with pytest.raises(ValueError, match="rows without a date"):
        client.new_observations(path, "OLD1", tidy=tidy)
    path.unlink()
    assert len(client.update_csv(path, "OLD1", tidy=tidy)) == 5


def test_update_csv_refuses_other_formats(client: INEClient, tmp_path: Path) -> None:
    """This function checks that an Excel file is refused by name and left as it is."""
    path = client.to_excel(tmp_path / "ipc.xlsx", "IPC251856")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="updates CSV files"):
        client.update_csv(path, "IPC251856")
    assert path.read_bytes() == before


def test_new_observations(client: INEClient, session: FakeSession) -> None:
    """This function checks that only new rows come back, plus revised ones unless turned off."""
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
    """This function checks that a CSV path works as the earlier extract; a missing one is empty."""
    path = client.to_csv(tmp_path / "old.csv", "IPC251856", tidy=True)
    _revise(session, 2.9, extra=True)
    new = client.new_observations(path, "IPC251856", tidy=True)
    assert list(new["date"]) == [pd.Timestamp("2026-01-01")]
    assert len(client.new_observations(tmp_path / "missing.csv", "IPC251856")) == 4


# --------------------------------------------------------------------------- #
# Live API (deselected by default; run with -m live)
# --------------------------------------------------------------------------- #
