"""
This module tests the command line (``ine_es.cli``) and the version agreement.

The CLI builds its own client, so the fake web service is plugged in at the
``requests.Session`` the client creates. Subcommands run through Fire, via
``cli([...])``.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For building answers
import logging  # For counting the CLI log handlers
import re  # For matching the error lines
from pathlib import Path  # For the repository root and tmp paths

import pandas as pd  # For reading back the written files
import pytest  # For fixtures and monkeypatching
import requests  # For a transport failure to report

import ine_es  # For the exported main and version
from ine_es import INEClient  # For patching the client's request method
from ine_es.cli import (
    _BOOL_FLAGS,  # For the flags pinned to True
    _Cli,  # For the facade's commands
    _configure_logging,  # For setting up logging twice
    cli,  # For running the command line
)
from tests.conftest import FakeSession  # For the fake INE web service

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeSession:
    """This function serves every client the CLI makes from the fake session, in ``tmp_path``."""
    session = FakeSession()
    monkeypatch.setattr("ine_es.client.requests.Session", lambda: session)
    monkeypatch.chdir(tmp_path)
    return session


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    """This function runs the CLI and returns what it printed on stdout."""
    cli(argv)
    return capsys.readouterr().out


def test_main_is_the_cli() -> None:
    """This function checks that ``ine_es.main`` is still exported: it is ``ine_es.cli.cli``."""
    assert ine_es.main is cli


def test_listings(fake: FakeSession, capsys: pytest.CaptureFixture[str]) -> None:
    """This function checks that every listing command prints a table."""
    out = _run(["operations", "--search", "labour", "--lang", "EN"], capsys)
    assert "ICLA" in out
    assert "description" not in out
    assert "Harmonised Labour Cost Index" in _run(
        ["operations", "--lang", "EN"], capsys
    )
    assert "24077" in _run(["tables", "IPC", "--lang", "EN"], capsys)
    assert "Type of data" in _run(["table-groups", "50913", "--lang", "EN"], capsys)
    out = _run(["table-group-values", "50913", "110926", "--lang", "EN"], capsys)
    assert "Annual change" in out
    out = _run(["table-series", "50902", "--filters", "3:74", "--lang", "EN"], capsys)
    assert "IPC251855" in out
    assert fake.params() == [("tv", "3:74")]
    out = _run(["operation-series", "IPC", "--page", "2", "--lang", "EN"], capsys)
    assert "IPC" in out
    assert fake.params() == [("page", "2")]
    assert "Provinces" in _run(
        ["variables", "--operation", "IPC", "--lang", "EN"], capsys
    )
    assert "NAC" in _run(["variables", "--lang", "EN"], capsys)
    assert "Albacete" in _run(["variable-values", "115", "--lang", "EN"], capsys)
    out = _run(["variable-values", "3", "--operation", "IPC", "--lang", "EN"], capsys)
    assert "Monthly variation rate" in out
    assert "Euros" in _run(["units", "--lang", "EN"], capsys)
    assert "Thousands" in _run(["scales", "--lang", "EN"], capsys)
    assert "Monthly" in _run(["periodicities", "--lang", "EN"], capsys)
    assert "Consumer Price Index" in _run(["publications", "--lang", "EN"], capsys)
    out = _run(["publication-dates", "8", "--lang", "EN"], capsys)
    assert "2011-01-14 09:00:00" in out


def test_operation_and_series_info(
    fake: FakeSession, capsys: pytest.CaptureFixture[str]
) -> None:
    """This function checks that an operation and a series are described."""
    out = _run(["operation", "IPC", "--lang", "EN"], capsys)
    assert out.startswith("IPC (id 25, IOE30138): Consumer Price Index (CPI)")
    assert "url: https://www.ine.es/dyngs/INEbase" in out
    out = _run(["series-info", "IPC251856", "--lang", "EN"], capsys)
    assert "IPC251856: National. Overall index. Annual change." in out
    assert "periodicity: Monthly | unit: Rates | scale: - | decimals: 1" in out
    assert "  ECOICOP Groups: Overall index" in out


def test_operation_without_url_or_description(
    fake: FakeSession, capsys: pytest.CaptureFixture[str]
) -> None:
    """This function checks that an operation with no page or description prints a dash."""
    fake.overrides["OPERACION/X"] = '{"Id": 1, "Codigo": "X", "Nombre": "x"}'
    out = _run(["operation", "X"], capsys)
    assert out.splitlines() == ["X (id 1, no IOE code): x", "url: -"]


def test_data_prints_and_writes(
    fake: FakeSession, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """This function checks that ``data`` prints a table, or writes a file under ``outputs/``."""
    out = _run(
        ["data", "IPC251856", "--start", "2025", "--end", "2025", "--lang", "EN"],
        capsys,
    )
    assert "IPC251856" in out
    assert ("date", "20250101:20251231") in fake.params()
    out = _run(
        [
            "data",
            "50902",
            "--filters",
            "762:304092",
            "--last-n",
            "2",
            "--tidy",
            "--out",
            "cpi.xlsx",
        ],
        capsys,
    )
    assert out.strip() == f"Wrote 8 rows to {Path('outputs') / 'cpi.xlsx'}"
    assert ("tv", "762:304092") in fake.params()
    stored = pd.read_excel(tmp_path / "outputs" / "cpi.xlsx", sheet_name="data")
    assert list(stored.columns) == ["date", "series", "series_name", "value", "unit"]
    out = _run(["data", "IPC251856,EPA86913", "--out", "./two.json"], capsys)
    assert "Wrote 7 rows" in out
    assert (tmp_path / "two.json").exists()


def test_data_without_rows(
    fake: FakeSession, capsys: pytest.CaptureFixture[str]
) -> None:
    """This function checks that an empty answer prints a line, not an empty table."""
    fake.overrides["DATOS_SERIE/NONE1"] = '{"COD": "NONE1", "Data": []}'
    assert _run(["data", "NONE1"], capsys).strip() == "No data."
    fake.overrides["OPERACIONES_DISPONIBLES"] = "[]"
    assert _run(["operations"], capsys).strip() == "No results."


def test_update_csv(
    fake: FakeSession, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """This function checks that ``update-csv`` creates, then leaves an up-to-date file alone."""
    target = Path("outputs") / "cpi.csv"
    out = _run(["update-csv", "cpi.csv", "IPC251856", "--tidy"], capsys)
    assert out.strip() == f"3 new/revised rows -> {target}"
    out = _run(["update-csv", "cpi.csv", "IPC251856", "--tidy"], capsys)
    assert out.strip() == f"0 new/revised rows -> {target}"
    out = _run(["update-csv", "t.csv", "50902", "--filters", "762:304092"], capsys)
    assert out.startswith("8 new/revised rows")
    assert len(pd.read_csv(tmp_path / "outputs" / "t.csv")) == 8


@pytest.mark.parametrize(
    "command",
    [["update-csv", "cpi.csv", "50902"], ["data", "50902", "--out", "cpi.csv"]],
)
def test_misspelt_option_leaves_the_file_alone(
    fake: FakeSession,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    command: list[str],
) -> None:
    """This function checks that ``--filter`` for ``--filters`` exits with code 2 before anything is fetched or written."""
    _run(["update-csv", "cpi.csv", "50902", "--filters", "762:304092"], capsys)
    stored = tmp_path / "outputs" / "cpi.csv"
    # Without its last row, any update or new file would change the bytes.
    before = b"".join(stored.read_bytes().splitlines(keepends=True)[:-1])
    stored.write_bytes(before)
    fake.calls.clear()
    with pytest.raises(SystemExit) as exc:
        cli([*command, "--filter", "762:304092"])
    assert exc.value.code == 2
    assert "Could not consume arg: --filter" in capsys.readouterr().err
    assert stored.read_bytes() == before
    assert not fake.calls


def test_short_options(
    fake: FakeSession, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """This function checks that ``-o`` and ``-t`` stand for ``--out`` and ``--tidy``."""
    out = _run(["data", "50902", "-o", "cpi.csv", "-t"], capsys)
    assert out.strip() == f"Wrote 8 rows to {Path('outputs') / 'cpi.csv'}"
    stored = pd.read_csv(tmp_path / "outputs" / "cpi.csv")
    assert list(stored.columns) == ["date", "series", "series_name", "value", "unit"]


def test_codes_stay_text(fake: FakeSession, capsys: pytest.CaptureFixture[str]) -> None:
    """This function checks that codes arrive as typed, though Fire would turn 00 into 0 and 50902 into an int."""
    fake.overrides["VALORES_GRUPOSTABLA/50913/00"] = "[]"
    _run(["table-group-values", "50913", "00"], capsys)
    assert fake.paths[-1] == "ES/VALORES_GRUPOSTABLA/50913/00"


def test_cache_flags(
    fake: FakeSession, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """This function checks that nothing is cached by default, ``--cache-dir`` opts in and ``--no-cache`` wins."""
    _run(["units"], capsys)
    _run(["units"], capsys)
    assert len(fake.calls) == 2
    assert not (tmp_path / "home" / ".cache" / "ine_es").exists()
    cache = str(tmp_path / "c")
    _run(["--cache-dir", cache, "units"], capsys)
    _run(["units", "--cache-dir", cache], capsys)
    assert len(fake.calls) == 3
    _run(["--cache-dir", cache, "--no-cache", "units"], capsys)
    assert len(fake.calls) == 4


def test_expected_errors_exit_1(
    fake: FakeSession, capsys: pytest.CaptureFixture[str]
) -> None:
    """This function checks that a bad extension, an unknown code or a bad option prints one line and exits with code 1."""
    with pytest.raises(SystemExit) as exc:
        cli(["data", "IPC251856", "--out", "x.txt"])
    assert exc.value.code == 1
    assert "unsupported extension '.txt'" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli(["data", "NOPE"])
    err = capsys.readouterr().err
    assert re.search(
        r"^Error: INE answered HTTP 500 for ES/DATOS_SERIE/NOPE", err, re.MULTILINE
    )
    with pytest.raises(SystemExit):
        cli(["units", "--lang", "PT"])
    assert "lang must be ES or EN" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli(["units", "--log-level", "loud"])
    assert "log_level must be one of" in capsys.readouterr().err


def test_data_before_1970(
    fake: FakeSession, capsys: pytest.CaptureFixture[str]
) -> None:
    """This function checks that a window before 1970, sent without any ``Fecha``, prints its rows."""
    data = [
        {"FK_TipoDato": 1, "FK_Periodo": month, "Anyo": 1969, "Valor": 1.0}
        for month in (12, 11)
    ]
    fake.overrides["DATOS_SERIE/OLD1"] = json.dumps({"COD": "OLD1", "Data": data})
    argv = ["data", "OLD1", "--start", "1969-11", "--end", "1969-12", "--tidy"]
    lines = _run(argv, capsys).splitlines()
    assert [line.split()[0] for line in lines[1:]] == ["1969-11-01", "1969-12-01"]


def test_table_without_dates_exits_1(
    fake: FakeSession, capsys: pytest.CaptureFixture[str]
) -> None:
    """This function checks that a table without dates prints one line instead of a traceback."""
    row = {"NombrePeriodo": "2025", "Valor": 1.5, "Secreto": False}
    fake.overrides["DATOS_TABLA/33387"] = json.dumps(
        [{"Nombre": "Biomasa", "Data": [row]}]
    )
    with pytest.raises(SystemExit) as exc:
        cli(["data", "33387"])
    assert exc.value.code == 1
    assert "Error: INE gives no dates" in capsys.readouterr().err


def test_http_failure_exit_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """This function checks that a transport failure is an expected error too."""

    def boom(self: INEClient, *args: object, **kwargs: object) -> object:
        msg = "connection refused"
        raise requests.ConnectionError(msg)

    monkeypatch.setattr(INEClient, "_get", boom)
    with pytest.raises(SystemExit):
        cli(["units"])
    assert "Error: connection refused" in capsys.readouterr().err


def test_logging_flags(
    fake: FakeSession, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """This function checks that ``--log-level`` goes to stderr; ``--log-file`` keeps DEBUG lines."""
    cli(
        [
            "data",
            "IPC251856",
            "--log-level",
            "info",
            "--log-file",
            "run.log",
            "--no-cache",
        ]
    )
    err = capsys.readouterr().err
    assert "Fetched 3 rows from 1 series" in err
    log = (tmp_path / "outputs" / "run.log").read_text("utf-8")
    assert "GET ES/DATOS_SERIE/IPC251856 det=1&date=:" in log


def test_configure_logging_replaces_handlers() -> None:
    """This function checks that a second set-up replaces the CLI handlers instead of stacking them."""
    _configure_logging("warning")
    _configure_logging("debug")
    log = logging.getLogger("ine_es")
    assert len([h for h in log.handlers if not isinstance(h, logging.NullHandler)]) == 1
    assert log.level == logging.DEBUG


def test_bool_flags() -> None:
    """This function checks that the flags pinned to True match the CLI's boolean parameters."""
    assert set(_BOOL_FLAGS) == {"tidy", "no_cache"}
    assert callable(_Cli.data)


def test_versions_agree() -> None:
    """This function checks that pyproject.toml, CITATION.cff, the README citation and the package agree."""
    pyproject = (ROOT / "pyproject.toml").read_text("utf-8")
    citation = (ROOT / "CITATION.cff").read_text("utf-8")
    readme = (ROOT / "README.md").read_text("utf-8")
    version = pyproject.split('version = "', 1)[1].split('"', 1)[0]
    assert f'version: "{version}"' in citation
    assert f"(version {version})" in readme
    assert ine_es.__version__ == version
