"""
This module provides shared fixtures: a fake INE web service built from recorded answers.

The tests never touch the network. :class:`FakeSession` stands in for the
``requests.Session`` the client uses and serves the small, real answers in
``tests/fixtures`` (recorded from https://servicios.ine.es on 2026-12-11; see
``tests/fixtures/NOTICE.md``), routed by the request path.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For decoding fixture files
import logging  # For resetting the package logger
import time  # For making sleeps return at once
from pathlib import Path  # For the fixtures folder
from typing import TYPE_CHECKING, Any  # For type-only imports and JSON values
from urllib.parse import urlsplit  # For the API path of a request

import pytest  # For the fixtures
from wrapkit import testing  # For the shared fake response

from ine_es import BASE_URL, INEClient  # For the client and the URL it builds
from ine_es.cli import _CLI_HANDLER_FLAG  # For finding the CLI's log handlers

if TYPE_CHECKING:
    from collections.abc import Iterator  # For the generator fixture's type hint

# wrapkit's fixtures: fresh throttles and an isolated home folder.
pytest_plugins = ["wrapkit.testing"]

FIXTURES = Path(__file__).resolve().parent / "fixtures"

# Request path (after the language) -> fixture file. "{lang}" is filled in.
ROUTES = {
    "DATOS_SERIE/IPC251856": "datos_serie_ipc_{lang}.json",
    "DATOS_SERIE/EOT753": "datos_serie_secret.json",
    "DATOS_SERIE/EPA86913": "datos_serie_quarterly.json",
    "DATOS_TABLA/50902": "datos_tabla.json",
    "OPERACIONES_DISPONIBLES": "operaciones.json",
    "OPERACION/IPC": "operacion.json",
    "TABLAS_OPERACION/IPC": "tablas_operacion.json",
    "GRUPOS_TABLA/50913": "grupos_tabla.json",
    "VALORES_GRUPOSTABLA/50913/110926": "valores_grupostabla.json",
    "SERIES_TABLA/50902": "series_tabla.json",
    "SERIES_OPERACION/IPC": "series_operacion.json",
    "SERIE/IPC251856": "serie.json",
    "VALORES_SERIE/IPC251856": "valores_serie.json",
    "VARIABLES": "variables.json",
    "VARIABLES_OPERACION/IPC": "variables_operacion.json",
    "VALORES_VARIABLE/115": "valores_variable.json",
    "VALORES_VARIABLEOPERACION/3/IPC": "valores_variableoperacion.json",
    "UNIDADES": "unidades.json",
    "ESCALAS": "escalas.json",
    "PERIODICIDADES": "periodicidades.json",
    "PUBLICACIONES": "publicaciones_operacion.json",
    "PUBLICACIONES_OPERACION/IPC": "publicaciones_operacion.json",
    "PUBLICACIONFECHA_PUBLICACION/8": "publicacion_fechas.json",
}

# INE's answer to an unknown series code: an HTML error page with HTTP 500.
HTML_500 = '<!DOCTYPE html>\n<html lang="es">\n<head>\n<title>500</title>'


def fixture_text(name: str) -> str:
    """This function returns a fixture file's text."""
    return (FIXTURES / name).read_text("utf-8")


def fixture_json(name: str) -> dict[str, Any]:
    """This function returns a fixture file's decoded JSON object."""
    payload: dict[str, Any] = json.loads(fixture_text(name))
    return payload


class FakeResponse(testing.FakeResponse):
    """This class is a canned ``requests.Response``: a status, a text body and headers."""

    def __init__(
        self, status: int = 200, text: str = "", headers: dict[str, str] | None = None
    ) -> None:
        """This method stores the status, the body and the headers (no encoding declared)."""
        super().__init__(status, text=text, headers=headers, encoding=None)


class FakeSession:
    """
    This class is a session that serves the recorded answers and logs every request.

    ``overrides`` maps a path (``"EN/DATOS_SERIE/X"``, or without the language)
    to a body or a :class:`FakeResponse`; ``queue`` holds responses served
    first, in order, whatever the path.
    """

    def __init__(self) -> None:
        """This method starts with no requests, overrides or queued responses."""
        self.calls: list[tuple[str, list[tuple[str, str]]]] = []
        self.sent_headers: list[dict[str, str] | None] = []
        self.timeouts: list[object] = []
        self.overrides: dict[str, str | FakeResponse] = {}
        self.queue: list[FakeResponse] = []
        self.headers: dict[str, str] = {}

    @property
    def paths(self) -> list[str]:
        """This method returns the request paths (language included), in order."""
        return [url.removeprefix(BASE_URL + "/") for url, _ in self.calls]

    def get(
        self,
        url: str,
        params: list[tuple[str, str]] | None = None,
        timeout: object = None,
        headers: dict[str, str] | None = None,
    ) -> FakeResponse:
        """This method logs the request and answers it (the fake never waits for ``timeout``)."""
        self.calls.append((url, list(params or [])))
        self.timeouts.append(timeout)
        self.sent_headers.append(headers)
        if self.queue:
            return self.queue.pop(0)
        path = urlsplit(url).path.split("/wstempus/js/", 1)[1]
        lang, _, rest = path.partition("/")
        for key in (path, rest):
            if key in self.overrides:
                hit = self.overrides[key]
                return hit if isinstance(hit, FakeResponse) else FakeResponse(text=hit)
        name = ROUTES.get(rest)
        if name is None:
            return FakeResponse(500, HTML_500)
        return FakeResponse(text=fixture_text(name.format(lang=lang.lower())))

    def params(self, index: int = -1) -> list[tuple[str, str]]:
        """This method returns the query parameters of one request (the last by default)."""
        return self.calls[index][1]


@pytest.fixture
def session() -> FakeSession:
    """This function returns a fresh fake session."""
    return FakeSession()


@pytest.fixture
def client(session: FakeSession) -> INEClient:
    """This function returns an English client on the fake session, without a disk cache."""
    return INEClient("EN", session=session, cache_dir=None)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]


@pytest.fixture(autouse=True)
def _isolated(
    monkeypatch: pytest.MonkeyPatch,
    wrapkit_fresh_throttles: None,
    isolated_home: Path,
) -> None:
    """
    This function keeps each test off the real clock, the network and the home folder.

    The shared throttle state is cleared (clients with the same key share the
    last request time across the process), sleeps return at once, and the
    home folder (where the default cache lives) is a temporary one. Tests
    that check the spacing replace the clock themselves (``_Clock`` in
    ``test_client.py``).
    """
    monkeypatch.setattr(time, "sleep", lambda _s: None)


@pytest.fixture(autouse=True)
def _reset_package_logger() -> Iterator[None]:
    """
    This function undoes the logging set-up a test (or the CLI) made.

    The CLI attaches handlers to the ``ine_es`` logger; left in place they
    would hold on to an earlier test's captured stderr.
    """
    yield
    log = logging.getLogger("ine_es")
    for handler in list(log.handlers):
        if getattr(handler, _CLI_HANDLER_FLAG, False):
            log.removeHandler(handler)
            handler.close()
    log.setLevel(logging.NOTSET)
