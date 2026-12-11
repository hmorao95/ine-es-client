"""Tests of the command line (``ine_es.cli``) and of the version agreement.

The CLI builds its own client, so the fake web service is plugged in at the
``requests.Session`` the client creates. Subcommands run through Fire, via
``main([...])``.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pandas as pd
import pytest
import requests

import ine_es
from ine_es import INEClient
from ine_es.__main__ import main as module_main
from ine_es.cli import _BOOL_FLAGS, _Cli, _configure_logging, main
from tests.conftest import FakeSession

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeSession:
    """Serve every client the CLI makes from the fake session, in ``tmp_path``."""
    session = FakeSession()
    monkeypatch.setattr("ine_es.client.requests.Session", lambda: session)
    monkeypatch.chdir(tmp_path)
    return session


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    """Run the CLI and return what it printed on stdout."""
    main(argv)
    return capsys.readouterr().out


def test_module_main_is_the_cli() -> None:
    """``python -m ine_es`` runs the same ``main``."""
    assert module_main is main
    assert ine_es.main is main


def test_listings(fake: FakeSession, capsys: pytest.CaptureFixture[str]) -> None:
    """Every listing command prints a table."""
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
    """Descriptions of an operation and of a series."""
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
    """An operation with no page or description prints a dash."""
    fake.overrides["OPERACION/X"] = '{"Id": 1, "Codigo": "X", "Nombre": "x"}'
    out = _run(["operation", "X"], capsys)
    assert out.splitlines() == ["X (id 1, no IOE code): x", "url: -"]


def test_data_prints_and_writes(
    fake: FakeSession, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """``data`` prints a table, or writes a file under ``outputs/``."""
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
    """An empty answer prints a line, not an empty table."""
    fake.overrides["DATOS_SERIE/NONE1"] = '{"COD": "NONE1", "Data": []}'
    assert _run(["data", "NONE1"], capsys).strip() == "No data."
    fake.overrides["OPERACIONES_DISPONIBLES"] = "[]"
    assert _run(["operations"], capsys).strip() == "No results."


def test_update_csv(
    fake: FakeSession, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """``update-csv`` creates, then leaves an up-to-date file alone."""
    target = Path("outputs") / "cpi.csv"
    out = _run(["update-csv", "cpi.csv", "IPC251856", "--tidy"], capsys)
    assert out.strip() == f"3 new/revised rows -> {target}"
    out = _run(["update-csv", "cpi.csv", "IPC251856", "--tidy"], capsys)
    assert out.strip() == f"0 new/revised rows -> {target}"
    out = _run(["update-csv", "t.csv", "50902", "--filters", "762:304092"], capsys)
    assert out.startswith("8 new/revised rows")
    assert len(pd.read_csv(tmp_path / "outputs" / "t.csv")) == 8


def test_codes_stay_text(fake: FakeSession, capsys: pytest.CaptureFixture[str]) -> None:
    """Fire would turn 00 into 0 and 50902 into an int; codes arrive as typed."""
    fake.overrides["VALORES_GRUPOSTABLA/50913/00"] = "[]"
    _run(["table-group-values", "50913", "00"], capsys)
    assert fake.paths[-1] == "ES/VALORES_GRUPOSTABLA/50913/00"


def test_cache_flags(
    fake: FakeSession, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """No cache by default; ``--cache-dir`` opts in; ``--no-cache`` wins."""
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
    """A bad extension, an unknown code or a bad option: one line, exit code 1."""
    with pytest.raises(SystemExit) as exc:
        main(["data", "IPC251856", "--out", "x.txt"])
    assert exc.value.code == 1
    assert "unsupported extension '.txt'" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["data", "NOPE"])
    err = capsys.readouterr().err
    assert re.search(
        r"^Error: INE answered HTTP 500 for ES/DATOS_SERIE/NOPE", err, re.MULTILINE
    )
    with pytest.raises(SystemExit):
        main(["units", "--lang", "PT"])
    assert "lang must be ES or EN" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["units", "--log-level", "loud"])
    assert "log_level must be one of" in capsys.readouterr().err


def test_http_failure_exit_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A transport failure is an expected error too."""

    def boom(self: INEClient, *args: object, **kwargs: object) -> object:
        msg = "connection refused"
        raise requests.ConnectionError(msg)

    monkeypatch.setattr(INEClient, "_get", boom)
    with pytest.raises(SystemExit):
        main(["units"])
    assert "Error: connection refused" in capsys.readouterr().err


def test_logging_flags(
    fake: FakeSession, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """``--log-level`` goes to stderr; ``--log-file`` keeps DEBUG lines."""
    main(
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
    """A second set-up replaces the CLI handlers instead of stacking them."""
    _configure_logging("warning")
    _configure_logging("debug")
    log = logging.getLogger("ine_es")
    assert len([h for h in log.handlers if not isinstance(h, logging.NullHandler)]) == 1
    assert log.level == logging.DEBUG


def test_bool_flags() -> None:
    """The flags pinned to True match the CLI's boolean parameters."""
    assert set(_BOOL_FLAGS) == {"tidy", "no_cache"}
    assert callable(_Cli.data)


def test_versions_agree() -> None:
    """pyproject.toml, CITATION.cff, the README citation and the package agree."""
    pyproject = (ROOT / "pyproject.toml").read_text("utf-8")
    citation = (ROOT / "CITATION.cff").read_text("utf-8")
    readme = (ROOT / "README.md").read_text("utf-8")
    version = pyproject.split('version = "', 1)[1].split('"', 1)[0]
    assert f'version: "{version}"' in citation
    assert f"(version {version})" in readme
    assert ine_es.__version__ == version
