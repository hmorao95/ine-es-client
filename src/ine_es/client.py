"""
This module is the reusable Python client for the Statistics Spain (INE) JSON API (Tempus3).

INE (Instituto Nacional de Estadística) serves INEbase through one JSON web
service, documented at https://www.ine.es/dyngs/DAB/en/index.htm?cid=1100::

    https://servicios.ine.es/wstempus/js/{EN|ES}/{FUNCTION}/{input}[?params]

Everything is organised around the time series (``IPC251856``). Series belong
to statistical operations (``IPC``, the CPI; also addressed by a numeric id,
``25``, or an IOE code, ``IOE30138``) and are grouped into tables (numeric
ids, such as ``50902``). Variables (province, ECOICOP group, data type, ...)
and their values describe each series.

API quirks this client hides:

* ``DATOS_SERIE`` without ``nult`` or ``date`` answers HTTP 404, so the client
  always sends a date range (``date=:`` for the whole series).
* ``nult`` (last n periods) silently overrides ``date``; the client refuses
  the combination instead of returning something else than asked.
* ``Fecha`` is an epoch in milliseconds at midnight, Madrid time, of the
  period's first day (``1761951600000`` is 2025-10-31 23:00 UTC, i.e. 1
  November 2025). Read as UTC it lands on the previous day, so it is converted
  to Madrid time first. Weekly data carry the week's Thursday, not its Monday.
* Observations before February 1970, whose epoch would be negative, come
  without ``Fecha``; they are dated from ``Anyo`` and ``FK_Periodo`` instead.
* An unknown series or operation answers HTTP 500 (or an empty 200), an
  unknown table HTTP 404, an unknown function a plain-text 200. HTTP 500 is
  therefore not retried; the other failures become ``ValueError`` or
  ``requests.HTTPError`` with a readable message.
* A request INE declines, such as a whole table that is too large, is answered
  with HTTP 200 and ``{"status": "No puede mostrarse por restricciones de
  volumen"}`` instead of data; the client raises ``ValueError`` with that text.
* Some numeric table ids belong to INE's PC-Axis files (TPX), not to Tempus3.
  ``DATOS_TABLA`` answers them with period names only, without series codes or
  ``Fecha``; the client raises ``ValueError`` because their rows have no date.
* ``DATOS_TABLA`` lists observations newest first; rows are returned oldest
  first, per series.
* Confidential cells come as ``"Secreto": true`` with ``"Valor": null``; they
  keep their row, with ``value`` NaN and ``secret`` True. A missing value that
  is not secret is NaN with ``secret`` False.

Example::

    from ine_es import INEClient

    ine = INEClient(lang="EN")
    ine.operations(search="consumer price")
    ine.tables("IPC")
    df = ine.series("IPC251856", start="2020")
    df = ine.table(50902, filters={762: 304092}, last_n=12, tidy=True)
"""

from __future__ import annotations  # For postponed evaluation of annotations

import dataclasses  # For a copy of the retry rules with this client's backoff
import json  # For decoding the answers
from pathlib import Path  # For the output file paths
from typing import (
    TYPE_CHECKING,  # For imports needed only by the type checker
    Any,  # For the query parameter values
    Literal,  # For the as_polars overload flags
    overload,  # For the pandas or polars return overloads
    override,  # For marking the BaseClient hooks
)
from urllib.parse import quote  # For escaping codes in the request path

import requests  # For the HTTP session and its errors
from wrapkit.cache import DiskCache  # For the opt-in disk cache of answers
from wrapkit.client import BaseClient  # For the shared HTTP client base
from wrapkit.frames import as_polars  # For converting results to polars
from wrapkit.http import RateLimit, RetryPolicy  # For the request limit and retry rules
from wrapkit.incremental import (
    select_new,  # For finding new rows
    update_frame,  # For updating a CSV in place
)
from wrapkit.io import frame_format, write_frame  # For writing frames to files
from wrapkit.log import package_logger  # For the package logger

from ine_es.frames import (
    _NUMERIC,  # For the columns read back as numbers
    _stored,  # For reading an earlier extract
    _value_columns,  # For the columns compared for revisions
    observations_frame,  # For flattening observation answers
    to_tidy,  # For the tidy output shape
)
from ine_es.models import Operation, SeriesInfo  # For the metadata records returned
from ine_es.parsing import (
    _as_list,  # For normalising answers to lists
    _clean,  # For cleaning text fields
    _codes,  # For normalising series codes
    _search,  # For filtering listings by a search term
    _text,  # For cleaned optional text fields
    is_table_id,  # For telling table ids from series codes
    records_frame,  # For turning listings into frames
    tv_params,  # For turning filters into tv values
)
from ine_es.periods import date_range, epoch_to_madrid  # For dates and period bounds

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence  # For parameter and code type hints
    from datetime import date  # For the date bound type hints

    import pandas as pd  # For the frame type hints
    import polars as pl  # For the polars return type hints
    from wrapkit.cache import CacheDir  # For the cache_dir type hint
    from wrapkit.http import Throttle  # For the throttle type hint
    from wrapkit.io import FrameFormat  # For the file format type hint

    from ine_es.parsing import Filters  # For the filters type hint


# The package logger. As a library it only emits records; the NullHandler keeps
# them silent until an application (or the CLI, see ``ine_es.cli``) attaches a
# handler. DEBUG: each request (path, parameters, status, time) and cache hits;
# INFO: one summary per fetch. The API is public: there is no key to hide.
logger = package_logger("ine_es")

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

#: Root of INE's JSON web service; the language and function follow.
BASE_URL = "https://servicios.ine.es/wstempus/js"

#: Default response language. INE's own (Spanish) labels are the complete ones;
#: some English translations are missing or partial.
DEFAULT_LANG = "ES"

#: The languages the API speaks.
LANGUAGES = ("ES", "EN")

#: The request limit this client keeps to. INE publishes none for the JSON API
#: (its reference pages state no number), so two requests per second is the
#: client's own polite default. Every client in the process shares it.
RATE_LIMIT = RateLimit(
    requests_per_second=2.0,
    source=(
        "no published limit; client default "
        "(https://www.ine.es/dyngs/DAB/en/index.htm?cid=1100, read 2026-12-11)"
    ),
)

# Distribution name, for the polars install hint and the User-Agent.
_DIST = "ine-es-client"

# Throttle key: every client in the process shares one request budget.
_HOST = "servicios.ine.es"

# Seconds a cached answer stays fresh by default.
_CACHE_TTL = 3600.0

# Statuses retried. HTTP 500 is left out on purpose: INE answers 500 for an
# unknown series or operation code, and retrying it only delays the error.
_RETRY_STATUSES = frozenset({429, 502, 503, 504})


# The row key of either shape, for incremental updates.
_KEY = ["series", "date"]


# Output formats of ``write``, by name.
_FORMATS: tuple[FrameFormat, ...] = ("csv", "excel", "parquet", "json")


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #


class INEClient(BaseClient):  # ruff: ignore[too-many-public-methods] - one method per INE function
    """
    This class is the HTTP client for INE's JSON API (Tempus3), with an optional disk cache.

    Every request goes through :meth:`_get`: answers are read from the disk
    cache when one is set and the answer is fresh, otherwise fetched with retries (429 and 502-504, with
    exponential backoff and ``Retry-After`` honoured) and at most
    :data:`RATE_LIMIT` requests per second, a budget every client in the
    process shares. The session, User-Agent, timeouts, throttle, retries and
    cache come from :class:`wrapkit.client.BaseClient`.

    Args:
        lang (str): Response language, ``"ES"`` (default) or ``"EN"``.
        cache_dir (CacheDir): Where to cache answers on disk. Off by default
            (``None``): every call asks INE. Pass a path, or
            :data:`wrapkit.cache.DEFAULT_CACHE_DIR` for ``~/.cache/ine_es``.
        cache_ttl (float): Seconds a cached answer stays fresh (one hour by
            default); ``0`` always refetches.
        requests_per_second (float | None): A slower rate than
            :data:`RATE_LIMIT`, or ``None`` for that rate. A faster one raises
            ``wrapkit.http.RateLimitError``.
        timeout (tuple[float, float]): Connect and read timeouts in seconds,
            kept as :attr:`connect_timeout` and :attr:`timeout`.
        max_retries (int): Retries of a transient failure.
        backoff (float): First retry wait in seconds, doubled each retry.
        session (requests.Session | None): A session to reuse; the client
            makes one when ``None``. Its requests carry this package's
            User-Agent unless the session has a User-Agent of its own.

    Raises:
        ValueError: If ``lang`` is not ``ES`` or ``EN``.
        RateLimitError: If ``requests_per_second`` exceeds :data:`RATE_LIMIT`.
    """

    distribution = _DIST
    project_url = "https://github.com/hmorao95/ine-es-client"
    default_base_url = BASE_URL
    default_timeout = 120.0
    default_connect_timeout = 10.0
    rate_limit = RATE_LIMIT
    # Keyed by host: every client in the process shares one budget.
    throttle_key = _HOST
    retry_policy = RetryPolicy(statuses=_RETRY_STATUSES)
    logger = logger
    default_cache_ttl = _CACHE_TTL

    # Independent HTTP settings, all with defaults and keyword-only.
    # ruff: ignore[too-many-parameters]
    def __init__(
        self,
        lang: str = DEFAULT_LANG,
        *,
        cache_dir: CacheDir = None,
        cache_ttl: float = _CACHE_TTL,
        requests_per_second: float | None = None,
        timeout: tuple[float, float] = (10.0, 120.0),
        max_retries: int = 4,
        backoff: float = 1.0,
        session: requests.Session | None = None,
    ) -> None:
        """This method stores the settings, opens the cache and sets up the session."""
        self.lang = _lang(lang)
        # Read by _retry_policy while the base class sets up.
        self._backoff = backoff
        connect, read = timeout if isinstance(timeout, tuple) else (None, timeout)
        super().__init__(
            timeout=read,
            connect_timeout=connect,
            session=session,
            requests_per_second=requests_per_second,
            max_retries=max_retries,
            cache_dir=cache_dir,
            cache_ttl=cache_ttl,
        )
        # What :attr:`cache` shows when caching is off: a cache that never
        # hits and never stores.
        self._no_cache = DiskCache(None, cache_ttl, logger=logger)

    @property
    def cache(self) -> DiskCache:
        """
        This method returns the disk cache; its ``directory`` is ``None`` when caching is off.

        Returns:
            DiskCache: The cache the client reads and writes.
        """
        return self._no_cache if self._cache is None else self._cache

    @property
    def retry(self) -> RetryPolicy:
        """
        This method returns the retry rules: 429 and 502-504, ``max_retries`` and ``backoff``.

        Returns:
            RetryPolicy: The rules every request uses.
        """
        return self._policy

    @property
    def throttle(self) -> Throttle:
        """
        This method returns the throttle every request waits on, shared by host.

        Returns:
            Throttle: The client's throttle.
        """
        return self._throttle

    @override
    def _retry_policy(self) -> RetryPolicy:
        """
        This method returns the retry rules with this client's ``backoff``.

        Returns:
            RetryPolicy: :attr:`retry_policy` with the first wait set to the
            ``backoff`` argument (``max_retries`` is applied by the base
            class).
        """
        return dataclasses.replace(self.retry_policy, backoff=self._backoff)

    @override
    def _repr_fields(self) -> dict[str, object]:
        """
        This method returns what ``repr`` shows: the language and the timeouts.

        Returns:
            dict[str, object]: ``lang``, then ``timeout`` and
            ``connect_timeout``.
        """
        return {"lang": self.lang, **super()._repr_fields()}

    @override
    def _cache_key(
        self, method: str, url: str, pairs: list[tuple[str, Any]], body: object
    ) -> str:
        """
        This method returns the cache key of a request, apart from 0.1.0's entries.

        Version 0.1.0 stored the decoded JSON under wrapkit's default key;
        the cache now stores the whole answer. The prefix gives the new
        entries other file names, so an old entry is never read as an answer
        (it is fetched again once).

        Args:
            method (str): The HTTP method.
            url (str): The URL, without parameters.
            pairs (list[tuple[str, Any]]): The query parameters.
            body (object): The request body (none: every request is a GET).

        Returns:
            str: ``answer-`` followed by wrapkit's default key.
        """
        return "answer-" + super()._cache_key(method, url, pairs, body)

    @override
    def _check(self, resp: requests.Response, label: str) -> None:
        """
        This method refuses an error status, an empty answer, one that is not JSON and INE's refusals.

        Runs before an answer is cached, so only good answers are stored.

        Args:
            resp (requests.Response): The answer, decoded as UTF-8.
            label (str): The request path, for the messages.

        Raises:
            requests.HTTPError: If INE answers with an error status.
            ValueError: If the answer is empty or not JSON (unknown code or
                function), or holds a ``status`` message instead of data (INE
                declines the request, such as a table that is too large).
        """
        if resp.status_code >= 400:  # ruff: ignore[magic-value-comparison] - HTTP errors
            msg = (
                f"INE answered HTTP {resp.status_code} for {label}; it answers "
                "404 or 500 for an unknown table, series or operation code."
            )
            raise requests.HTTPError(msg, response=resp)
        text = resp.text.strip()
        if not text:
            msg = f"INE returned an empty answer for {label}; is the code right?"
            raise ValueError(msg)
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            msg = f"INE returned no JSON for {label}: {text[:200]!r}"
            raise ValueError(msg) from exc
        # Every object of INE's data has one of these keys; a refusal has none.
        if (
            isinstance(payload, dict)
            and "status" in payload
            and not payload.keys() & {"Id", "COD", "Data"}
        ):
            msg = (
                f"INE declined {label}: {payload['status']}. If the answer is too "
                "large, ask for less with filters, start, end or last_n."
            )
            raise ValueError(msg)

    # -- HTTP ------------------------------------------------------------- #

    def _get(
        self,
        function: str,
        item: object = None,
        params: Mapping[str, Any] | None = None,
        *,
        lang: str | None = None,
    ) -> Any:  # ruff: ignore[any-type] - decoded JSON
        """
        This method sends a GET for one API function and returns its decoded JSON (cached).

        Args:
            function (str): The API function, such as ``DATOS_SERIE``.
            item (object): Its input (a code or id; ``"762/IPC"`` for two),
                or ``None``.
            params (Mapping[str, Any] | None): Query parameters; ``None``
                values are dropped and a list repeats the parameter.
            lang (str | None): Language; the client's when ``None``.

        Returns:
            Any: The decoded answer.

        Raises:
            requests.HTTPError: If INE answers with an error status.
            ValueError: If the answer is empty or not JSON (unknown code or
                function), or INE declines the request.
        """  # ruff: ignore[extraneous-docstring-exception] - raised by _check
        path = f"{_lang(lang or self.lang)}/{function}"
        if item is not None:
            # Two-part inputs (variable/operation) keep their slash.
            path += "/" + quote(str(item).strip(), safe="/")
        resp = self._send("GET", path, params=_pairs(params), label=path, cache=True)
        return json.loads(resp.text)

    def _list(
        self,
        function: str,
        item: object = None,
        params: Mapping[str, Any] | None = None,
        *,
        lang: str | None = None,
    ) -> pd.DataFrame:
        """
        This method sends a GET for a listing function and returns it as a frame (see :func:`records_frame`).

        Args:
            function (str): The API function.
            item (object): Its input, or ``None``.
            params (Mapping[str, Any] | None): Query parameters.
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: One row per item.
        """
        return records_frame(_as_list(self._get(function, item, params, lang=lang)))

    def raw(
        self,
        function: str,
        item: object = None,
        *,
        lang: str | None = None,
        **params: Any,
    ) -> Any:  # ruff: ignore[any-type] - decoded JSON
        """
        This method calls any API function and returns the decoded JSON as it comes.

        For functions this client does not wrap (``CLASIFICACIONES``,
        ``VALORES_HIJOS``, ``SERIE_METADATAOPERACION``, ...).

        Args:
            function (str): The function name, such as ``VALORES_HIJOS``.
            item (object): Its input, such as ``"70/8997"``, or ``None``.
            lang (str | None): Language; the client's when ``None``.
            **params (Any): Query parameters (``det=2``, ``tip="A"``, ...).

        Returns:
            Any: The decoded answer.
        """
        return self._get(function.upper(), item, params, lang=lang)

    # -- Operations and tables ---------------------------------------------- #

    def operations(
        self,
        search: str | None = None,
        *,
        geo: int | None = None,
        lang: str | None = None,
    ) -> pd.DataFrame:
        """
        This method lists the statistical operations available (``OPERACIONES_DISPONIBLES``).

        Args:
            search (str | None): Keep operations whose name or codes contain
                this text (accents and case ignored). INE's API has no search;
                the filter runs on the full list.
            geo (int | None): ``1`` for operations with regional breakdowns,
                ``0`` for national ones only, ``None`` for all.
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``ioe_code``, ``name``,
            ``description``, ``code`` and ``url``, one row per operation.
        """
        frame = self._list("OPERACIONES_DISPONIBLES", params={"geo": geo}, lang=lang)
        return _search(frame, search, ("name", "code", "ioe_code"))

    def operation(self, code: str | int, *, lang: str | None = None) -> Operation:
        # The ValueError comes from `_get`, not from a raise here.
        # ruff: ignore[extraneous-docstring-exception]
        """
        This method describes one operation (``OPERACION``).

        Args:
            code (str | int): ``IPC``, ``25`` or ``IOE30138``.
            lang (str | None): Language; the client's when ``None``.

        Returns:
            Operation: Its ids, name, description and INEbase page.

        Raises:
            ValueError: If the operation is unknown.
        """
        node = _as_dict(self._get("OPERACION", code, lang=lang), "OPERACION")
        return Operation(
            id=int(node["Id"]),
            code=str(_clean(node.get("Codigo")) or ""),
            ioe_code=_text(node.get("Cod_IOE")),
            name=str(_clean(node.get("Nombre")) or ""),
            description=_text(node.get("Descripcion")),
            url=_text(node.get("Url")),
        )

    def tables(
        self,
        operation: str | int,
        search: str | None = None,
        *,
        geo: int | None = None,
        lang: str | None = None,
    ) -> pd.DataFrame:
        """
        This method lists the tables of an operation (``TABLAS_OPERACION``).

        Args:
            operation (str | int): ``IPC``, ``25`` or ``IOE30138``.
            search (str | None): Keep tables whose name contains this text.
            geo (int | None): ``1`` for tables with regional breakdowns, ``0``
                for national ones, ``None`` for all.
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id`` (the table id for :meth:`table`),
            ``name``, ``code``, ``periodicity_id``, ``publication_id``, the
            first (and, for closed tables, last) period and year, and
            ``last_modified``.
        """
        frame = self._list("TABLAS_OPERACION", operation, {"geo": geo}, lang=lang)
        return _search(frame, search, ("name", "code"))

    def table_groups(
        self, table_id: str | int, *, lang: str | None = None
    ) -> pd.DataFrame:
        """
        This method lists the selection groups that define a table (``GRUPOS_TABLA``).

        Args:
            table_id (str | int): The table id.
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id`` and ``name``.
        """
        return self._list("GRUPOS_TABLA", table_id, lang=lang)

    def table_group_values(
        self, table_id: str | int, group_id: str | int, *, lang: str | None = None
    ) -> pd.DataFrame:
        """
        This method lists the values of one group of a table (``VALORES_GRUPOSTABLA``).

        The ``variable_id`` and ``id`` of a row make a ``filters`` pair for
        :meth:`table` (``{variable_id: id}``).

        Args:
            table_id (str | int): The table id.
            group_id (str | int): The group id (see :meth:`table_groups`).
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``variable_id``, ``name`` and ``code``.
        """
        return self._list("VALORES_GRUPOSTABLA", f"{table_id}/{group_id}", lang=lang)

    def table_series(
        self, table_id: str | int, filters: Filters = None, *, lang: str | None = None
    ) -> pd.DataFrame:
        """
        This method lists the series of a table (``SERIES_TABLA``), optionally filtered.

        Args:
            table_id (str | int): The table id.
            filters (Filters): ``tv`` filters, as for :meth:`table`.
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``series`` (the code), ``operation_id``,
            ``name``, ``decimals``, ``periodicity_id``, ``publication_id``,
            ``classification_id``, ``scale_id`` and ``unit_id``.
        """
        return self._list(
            "SERIES_TABLA", table_id, {"tv": tv_params(filters) or None}, lang=lang
        )

    def operation_series(
        self, operation: str | int, page: int = 1, *, lang: str | None = None
    ) -> pd.DataFrame:
        """
        This method lists the series of an operation, one page at a time (``SERIES_OPERACION``).

        Large operations have tens of thousands of series; INE pages them
        (10,000 per page for the CPI). An empty frame means past the last page.

        Args:
            operation (str | int): ``IPC``, ``25`` or ``IOE30138``.
            page (int): The page, from 1.
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: The same columns as :meth:`table_series`.
        """
        return self._list("SERIES_OPERACION", operation, {"page": int(page)}, lang=lang)

    # -- Series and variables ---------------------------------------------- #

    def series_info(self, code: str, *, lang: str | None = None) -> SeriesInfo:
        # The ValueError comes from `_get`, not from a raise here.
        # ruff: ignore[extraneous-docstring-exception]
        """
        This method describes a series (``SERIE`` with friendly names and metadata).

        Args:
            code (str): The series code, such as ``IPC251856``.
            lang (str | None): Language; the client's when ``None``.

        Returns:
            SeriesInfo: Name, operation, periodicity, unit, scale, decimals
            and the variable values that define it.

        Raises:
            ValueError: If the series is unknown.
        """
        node = _as_dict(self._get("SERIE", code, {"tip": "AM"}, lang=lang), "SERIE")
        variables = {
            str(_clean(m.get("T3_Variable")) or ""): str(_clean(m.get("Nombre")) or "")
            for m in _as_list(node.get("MetaData"))
            if isinstance(m, dict)
        }
        decimals = node.get("Decimales")
        return SeriesInfo(
            code=str(node.get("COD") or code),
            name=str(_clean(node.get("Nombre")) or ""),
            operation=_text(node.get("T3_Operacion")),
            periodicity=_text(node.get("T3_Periodicidad")),
            publication=_text(node.get("T3_Publicacion")),
            classification=_text(node.get("T3_Clasificacion")),
            unit=_text(node.get("T3_Unidad")),
            scale=_text(node.get("T3_Escala")),
            decimals=int(decimals) if decimals is not None else None,
            variables=variables,
        )

    def series_values(self, code: str, *, lang: str | None = None) -> pd.DataFrame:
        """
        This method lists the variable values that define a series (``VALORES_SERIE``).

        Args:
            code (str): The series code.
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``variable_id``, ``name`` and ``code``.
        """
        return self._list("VALORES_SERIE", code, lang=lang)

    def variables(
        self,
        operation: str | int | None = None,
        search: str | None = None,
        *,
        lang: str | None = None,
    ) -> pd.DataFrame:
        """
        This method lists variables: all of them, or those of one operation.

        Uses ``VARIABLES`` or ``VARIABLES_OPERACION``.

        Args:
            operation (str | int | None): An operation, or ``None`` for every
                variable in Tempus3.
            search (str | None): Keep variables whose name contains this text.
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``name`` and ``code``.
        """
        frame = (
            self._list("VARIABLES", lang=lang)
            if operation is None
            else self._list("VARIABLES_OPERACION", operation, lang=lang)
        )
        return _search(frame, search, ("name", "code"))

    def variable_values(
        self,
        variable_id: str | int,
        operation: str | int | None = None,
        *,
        lang: str | None = None,
    ) -> pd.DataFrame:
        """
        This method lists the values of a variable, optionally within one operation.

        Uses ``VALORES_VARIABLE`` or ``VALORES_VARIABLEOPERACION``.

        Args:
            variable_id (str | int): The variable id (115 is provinces).
            operation (str | int | None): Restrict to the values used by this
                operation.
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``variable_id``, ``name``, ``code``
            and, for hierarchical variables, ``parent_ids``.
        """
        if operation is None:
            return self._list("VALORES_VARIABLE", variable_id, lang=lang)
        return self._list(
            "VALORES_VARIABLEOPERACION", f"{variable_id}/{operation}", lang=lang
        )

    # -- Reference metadata -------------------------------------------------- #

    def units(self, *, lang: str | None = None) -> pd.DataFrame:
        """
        This method lists the units of measure (``UNIDADES``).

        Args:
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``name``, ``code`` and ``abbreviation``.
        """
        return self._list("UNIDADES", lang=lang)

    def scales(self, *, lang: str | None = None) -> pd.DataFrame:
        """
        This method lists the scales (``ESCALAS``): the power of ten a value is given in.

        Args:
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``name``, ``factor`` (such as
            ``1E3``), ``code`` and ``abbreviation``.
        """
        return self._list("ESCALAS", lang=lang)

    def periodicities(self, *, lang: str | None = None) -> pd.DataFrame:
        """
        This method lists the periodicities (``PERIODICIDADES``): monthly is 1, annual 12.

        Args:
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``name`` and ``code``.
        """
        return self._list("PERIODICIDADES", lang=lang)

    def publications(
        self, operation: str | int | None = None, *, lang: str | None = None
    ) -> pd.DataFrame:
        """
        This method lists publications: all, or those of one operation.

        Uses ``PUBLICACIONES`` or ``PUBLICACIONES_OPERACION``.

        Args:
            operation (str | int | None): An operation, or ``None`` for all.
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``name``, ``periodicity_id`` and
            ``last_publication_date_id``.
        """
        if operation is None:
            return self._list("PUBLICACIONES", lang=lang)
        return self._list("PUBLICACIONES_OPERACION", operation, lang=lang)

    def publication_dates(
        self, publication_id: str | int, *, lang: str | None = None
    ) -> pd.DataFrame:
        """
        This method lists the release dates of a publication (``PUBLICACIONFECHA_PUBLICACION``).

        Args:
            publication_id (str | int): The publication id (8 is the monthly CPI).
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``publication_id``, ``name``,
            ``date`` (release time, Madrid, without a time zone),
            ``period_id`` and ``year`` of the period released.
        """
        frame = self._list("PUBLICACIONFECHA_PUBLICACION", publication_id, lang=lang)
        if "date" in frame.columns:
            frame["date"] = epoch_to_madrid(frame["date"])
        return frame

    # -- Data ---------------------------------------------------------------- #

    @overload
    def series(
        self,
        codes: str | Sequence[str],
        *,
        start: str | date | int | None = ...,
        end: str | date | int | None = ...,
        last_n: int | None = ...,
        lang: str | None = ...,
        tidy: bool = ...,
        as_polars: Literal[False] = ...,
    ) -> pd.DataFrame: ...

    @overload
    def series(
        self,
        codes: str | Sequence[str],
        *,
        start: str | date | int | None = ...,
        end: str | date | int | None = ...,
        last_n: int | None = ...,
        lang: str | None = ...,
        tidy: bool = ...,
        as_polars: Literal[True],
    ) -> pl.DataFrame: ...

    # Every argument after the codes is optional and keyword-only.
    # ruff: ignore[too-many-parameters]
    def series(
        self,
        codes: str | Sequence[str],
        *,
        start: str | date | int | None = None,
        end: str | date | int | None = None,
        last_n: int | None = None,
        lang: str | None = None,
        tidy: bool = False,
        as_polars: bool = False,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        This method fetches one or more series (``DATOS_SERIE``), one request per series.

        Args:
            codes (str | Sequence[str]): A series code (``IPC251856``), a
                comma-separated list, or a list of codes.
            start (str | date | int | None): First period, inclusive: a year
                (``2020``), quarter (``2020-Q2``), month (``2020-06``), day or
                date. A period counts from its first day.
            end (str | date | int | None): Last period, inclusive; a year,
                quarter or month covers the whole period.
            last_n (int | None): Only the last ``n`` periods (``nult``); not
                with ``start``/``end``.
            lang (str | None): Language; the client's when ``None``.
            tidy (bool): Return the shared tidy shape (see :meth:`table`).
            as_polars (bool): Return a ``polars.DataFrame`` (needs the
                ``polars`` extra).

        Returns:
            pd.DataFrame | pl.DataFrame: The observations (see :meth:`table`
            for the columns).
        """
        frame = self._series_frame(
            codes, start=start, end=end, last_n=last_n, lang=lang, tidy=tidy
        )
        return as_polars_frame(frame) if as_polars else frame

    @overload
    def table(
        self,
        table_id: str | int,
        *,
        filters: Filters = ...,
        start: str | date | int | None = ...,
        end: str | date | int | None = ...,
        last_n: int | None = ...,
        lang: str | None = ...,
        tidy: bool = ...,
        as_polars: Literal[False] = ...,
    ) -> pd.DataFrame: ...

    @overload
    def table(
        self,
        table_id: str | int,
        *,
        filters: Filters = ...,
        start: str | date | int | None = ...,
        end: str | date | int | None = ...,
        last_n: int | None = ...,
        lang: str | None = ...,
        tidy: bool = ...,
        as_polars: Literal[True],
    ) -> pl.DataFrame: ...

    # Every argument after the table id is optional and keyword-only.
    # ruff: ignore[too-many-parameters]
    def table(
        self,
        table_id: str | int,
        *,
        filters: Filters = None,
        start: str | date | int | None = None,
        end: str | date | int | None = None,
        last_n: int | None = None,
        lang: str | None = None,
        tidy: bool = False,
        as_polars: bool = False,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        This method fetches every series of a table (``DATOS_TABLA``) in one request.

        The default shape has one row per series and period, oldest first
        within each series, with the columns ``series`` (code),
        ``series_name``, ``date`` (the period's first day, or the Thursday
        of a week), ``year``, ``period_id`` (INE's period: 1-12 months, 19-22
        quarters, 26-27 half-years, 28 year, 29-81 weeks 1-53),
        ``data_type_id`` (1 final, 2 provisional, ...), ``value``
        (``float64``), ``secret`` (a confidential cell; its value is NaN),
        ``unit``, ``scale`` (``<NA>`` for units) and ``scale_factor``
        (``1000.0`` for thousands). Values are as published: multiply by
        ``scale_factor`` for plain units.

        With ``tidy=True`` it is the shape shared by the author's wrappers:
        ``date``, ``series``, ``series_name``, ``value`` and ``unit`` (with the
        scale in brackets, such as ``Persons (Thousands)``). Confidential and
        missing cells keep their row, with ``value`` NaN.

        Args:
            table_id (str | int): The table id, such as ``50902``.
            filters (Filters): Server-side ``tv`` filters: ``{variable_id:
                value_id}`` (a list of value ids repeats the variable), or
                ``"variable:value"`` texts. Pairs of one table group come
                from :meth:`table_group_values`.
            start (str | date | int | None): First period, inclusive.
            end (str | date | int | None): Last period, inclusive.
            last_n (int | None): Only the last ``n`` periods; not with
                ``start``/``end``.
            lang (str | None): Language; the client's when ``None``.
            tidy (bool): Return the tidy shape.
            as_polars (bool): Return a ``polars.DataFrame``.

        Returns:
            pd.DataFrame | pl.DataFrame: The observations.
        """
        frame = self._table_frame(
            table_id,
            filters=filters,
            start=start,
            end=end,
            last_n=last_n,
            lang=lang,
            tidy=tidy,
        )
        return as_polars_frame(frame) if as_polars else frame

    @overload
    def data(
        self,
        code: str | int | Sequence[str],
        *,
        as_polars: Literal[False] = ...,
        **kwargs: Any,
    ) -> pd.DataFrame: ...

    @overload
    def data(
        self,
        code: str | int | Sequence[str],
        *,
        as_polars: Literal[True],
        **kwargs: Any,
    ) -> pl.DataFrame: ...

    def data(
        self, code: str | int | Sequence[str], *, as_polars: bool = False, **kwargs: Any
    ) -> pd.DataFrame | pl.DataFrame:
        """
        This method fetches a table (an id of digits only) or series (any other code).

        The single entry point behind the file writers, the incremental
        updates and the CLI.

        Args:
            code (str | int | Sequence[str]): A table id (``50902``), or one
                or more series codes.
            as_polars (bool): Return a ``polars.DataFrame``.
            **kwargs (Any): Passed to :meth:`table` or :meth:`series`
                (``start``, ``end``, ``last_n``, ``tidy``; ``filters`` for
                tables only).

        Returns:
            pd.DataFrame | pl.DataFrame: The observations.
        """
        frame = self._fetch(code, **kwargs)
        return as_polars_frame(frame) if as_polars else frame

    def _fetch(self, code: str | int | Sequence[str], **kwargs: Any) -> pd.DataFrame:
        """
        This method fetches a table or series as a pandas frame (see :meth:`data`).

        Args:
            code (str | int | Sequence[str]): A table id or series codes.
            **kwargs (Any): Options of :meth:`table` or :meth:`series`.

        Returns:
            pd.DataFrame: The observations.

        Raises:
            ValueError: If ``filters`` is given for series.
        """
        if isinstance(code, (str, int)) and is_table_id(code):
            return self._table_frame(code, **kwargs)
        if kwargs.pop("filters", None) is not None:
            msg = "filters apply to tables only, not to series codes."
            raise ValueError(msg)
        codes = [str(code)] if isinstance(code, int) else code
        return self._series_frame(codes, **kwargs)

    # Same arguments as ``series``, without ``as_polars``.
    def _series_frame(
        self,
        codes: str | Sequence[str],
        *,
        start: str | date | int | None = None,
        end: str | date | int | None = None,
        last_n: int | None = None,
        lang: str | None = None,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        This method implements :meth:`series` in pandas (see the arguments there).

        Returns:
            pd.DataFrame: The default or tidy shape.
        """
        params = _data_params(start, end, last_n)
        payloads = [
            _as_dict(self._get("DATOS_SERIE", code, params, lang=lang), "DATOS_SERIE")
            for code in _codes(codes)
        ]
        frame = observations_frame(payloads)
        logger.info("Fetched %d rows from %d series", len(frame), len(payloads))
        return to_tidy(frame) if tidy else frame

    # Same arguments as ``table``, without ``as_polars``.
    # ruff: ignore[too-many-parameters]
    def _table_frame(
        self,
        table_id: str | int,
        *,
        filters: Filters = None,
        start: str | date | int | None = None,
        end: str | date | int | None = None,
        last_n: int | None = None,
        lang: str | None = None,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        This method implements :meth:`table` in pandas (see the arguments there).

        Returns:
            pd.DataFrame: The default or tidy shape.
        """
        params = _data_params(start, end, last_n)
        params["tv"] = tv_params(filters) or None
        payload = self._get("DATOS_TABLA", str(table_id).strip(), params, lang=lang)
        series = [p for p in _as_list(payload) if isinstance(p, dict)]
        frame = observations_frame(series)
        logger.info(
            "Table %s: fetched %d rows from %d series",
            table_id,
            len(frame),
            len(series),
        )
        return to_tidy(frame) if tidy else frame

    # -- Files and incremental updates ------------------------------------ #

    def write(
        self,
        path: str | Path,
        code: str | int | Sequence[str],
        fmt: FrameFormat | None = None,
        **kwargs: Any,
    ) -> Path:
        """
        This method fetches a table or series and writes it to a file.

        Args:
            path (str | Path): The destination; its folder must exist.
            code (str | int | Sequence[str]): A table id or series codes.
            fmt (FrameFormat | None): ``csv``, ``excel``, ``parquet`` or
                ``json``; chosen by the extension when ``None``.
            **kwargs (Any): Passed to :meth:`data` (``start``, ``tidy``, ...).

        Returns:
            Path: The path written.

        Raises:
            ValueError: If ``fmt`` is not a known format.
        """
        if fmt is not None and fmt not in _FORMATS:
            msg = f"fmt must be one of {', '.join(_FORMATS)}, got {fmt!r}."
            raise ValueError(msg)
        frame = self._fetch(code, **kwargs)
        out = write_frame(frame, path, fmt)
        logger.info("Wrote %d rows to %s", len(frame), out)
        return out

    def to_csv(
        self, path: str | Path, code: str | int | Sequence[str], **kwargs: Any
    ) -> Path:
        """
        This method fetches a table or series and writes it to CSV.

        Args:
            path (str | Path): The ``.csv`` destination.
            code (str | int | Sequence[str]): A table id or series codes.
            **kwargs (Any): Passed to :meth:`data`.

        Returns:
            Path: The path written.
        """
        return self.write(path, code, "csv", **kwargs)

    def to_excel(
        self, path: str | Path, code: str | int | Sequence[str], **kwargs: Any
    ) -> Path:
        """
        This method fetches a table or series and writes it to an Excel sheet named ``data``.

        Args:
            path (str | Path): The ``.xlsx`` destination.
            code (str | int | Sequence[str]): A table id or series codes.
            **kwargs (Any): Passed to :meth:`data`.

        Returns:
            Path: The path written.
        """
        return self.write(path, code, "excel", **kwargs)

    def to_parquet(
        self, path: str | Path, code: str | int | Sequence[str], **kwargs: Any
    ) -> Path:
        """
        This method fetches a table or series and writes it to Parquet.

        Args:
            path (str | Path): The ``.parquet`` destination.
            code (str | int | Sequence[str]): A table id or series codes.
            **kwargs (Any): Passed to :meth:`data`.

        Returns:
            Path: The path written.
        """
        return self.write(path, code, "parquet", **kwargs)

    def to_json(
        self, path: str | Path, code: str | int | Sequence[str], **kwargs: Any
    ) -> Path:
        """
        This method fetches a table or series and writes it to JSON (a list of records).

        Args:
            path (str | Path): The ``.json`` destination.
            code (str | int | Sequence[str]): A table id or series codes.
            **kwargs (Any): Passed to :meth:`data`.

        Returns:
            Path: The path written.
        """
        return self.write(path, code, "json", **kwargs)

    def new_observations(
        self,
        existing: pd.DataFrame | str | Path,
        code: str | int | Sequence[str],
        *,
        include_revisions: bool = True,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """
        This method fetches only what an earlier extract is missing.

        Given what was fetched before (a frame, or the path of a CSV written
        by this client), fetch the data again and return only the rows that
        are new: new periods and new series. With ``include_revisions`` (the
        default) rows whose value, unit or status INE has since revised come
        back too. It is the file-free half of :meth:`update_csv`, and like it
        raises ``ValueError`` for an extract with rows without a date.

        Args:
            existing (pd.DataFrame | str | Path): The earlier extract or a CSV.
            code (str | int | Sequence[str]): A table id or series codes.
            include_revisions (bool): Also return revised rows.
            **kwargs (Any): Passed to :meth:`data`. Use the same shape
                (``tidy`` or not) as the earlier extract.

        Returns:
            pd.DataFrame: The new (and revised) rows; empty when up to date.
        """
        fresh = self._fetch(code, **kwargs)
        stored = _stored(existing, fresh)
        new = select_new(
            fresh,
            stored,
            _KEY,
            _value_columns(fresh),
            include_revisions=include_revisions,
        )
        logger.info("%d new or revised rows", len(new))
        return new

    def update_csv(
        self, path: str | Path, code: str | int | Sequence[str], **kwargs: Any
    ) -> pd.DataFrame:
        """
        This method keeps a CSV current: appends new rows, overwrites revised ones.

        The first run writes the whole extract (no file is created when there
        is no data). Later runs fetch it again and upsert on the row key
        (``series`` and ``date``): new observations are appended, revised
        values replace stored ones, and history the fetch no longer covers is
        kept. An unchanged file is left untouched. The update is wrapkit's
        ``update_frame``: the file is sorted by series and date from the first
        run on and has the same bytes on every run, and a stored file of
        another shape raises ``wrapkit.incremental.SchemaChangeError``. A file
        with rows without a date, as 0.3.0 and earlier stored observations
        before February 1970, raises ``ValueError``: delete it and run again.

        Args:
            path (str | Path): The CSV to create or update.
            code (str | int | Sequence[str]): A table id or series codes.
            **kwargs (Any): Passed to :meth:`data`. Use the same shape on
                every run.

        Returns:
            pd.DataFrame: The rows added or revised; empty when the file was
            already up to date.
        """
        path = Path(path)
        fresh = self._fetch(code, **kwargs)
        if fresh.empty:
            if not path.exists() or path.stat().st_size == 0:
                logger.warning("No data: %s was not created", path)
            else:
                logger.info("%s is already up to date", path)
            return fresh
        if frame_format(path) == "csv":
            _stored(path, fresh)  # Refuses a file that holds rows without a date.
        result = update_frame(
            path,
            fresh,
            _KEY,
            value_cols=_value_columns(fresh),
            number_cols=[c for c in _NUMERIC if c in fresh.columns],
        )
        if result.created:
            logger.info("Created %s with %d rows", path, result.rows)
        elif not result.written:
            logger.info("%s is already up to date", path)
        else:
            logger.info(
                "Upserted %d new/revised rows into %s (%d rows in all)",
                len(result.changes),
                path,
                result.rows,
            )
        return result.changes


# --------------------------------------------------------------------------- #
# Module helpers
# --------------------------------------------------------------------------- #


def _lang(lang: str) -> str:
    """
    This function checks and normalises a language.

    Args:
        lang (str): ``ES`` or ``EN`` (any case).

    Returns:
        str: The language in upper case.

    Raises:
        ValueError: If it is neither.
    """
    code = str(lang).strip().upper()
    if code not in LANGUAGES:
        msg = f"lang must be ES or EN, got {lang!r}."
        raise ValueError(msg)
    return code


def _pairs(params: Mapping[str, Any] | None) -> list[tuple[str, str]]:
    """
    This function turns query parameters into (name, value) pairs; a list repeats its name.

    Args:
        params (Mapping[str, Any] | None): The parameters; ``None`` values
            are dropped.

    Returns:
        list[tuple[str, str]]: The pairs, in order.
    """
    pairs: list[tuple[str, str]] = []
    for name, value in (params or {}).items():
        if value is None:
            continue
        values = value if isinstance(value, (list, tuple)) else [value]
        pairs.extend((name, str(v)) for v in values)
    return pairs


def _data_params(
    start: str | date | int | None, end: str | date | int | None, last_n: int | None
) -> dict[str, Any]:
    """
    This function builds the parameters of a data request.

    ``det=1`` puts the unit and scale names in the answer. Without ``nult``
    the date range is always sent: ``DATOS_SERIE`` answers 404 without one.

    Args:
        start (str | date | int | None): First period.
        end (str | date | int | None): Last period.
        last_n (int | None): Last ``n`` periods.

    Returns:
        dict[str, Any]: The parameters.

    Raises:
        ValueError: If ``last_n`` is combined with a bound or is not positive.
    """
    if last_n is not None:
        if start is not None or end is not None:
            # INE applies nult and silently ignores date.
            msg = "last_n cannot be combined with start or end."
            raise ValueError(msg)
        if int(last_n) < 1:
            msg = f"last_n must be 1 or more, got {last_n!r}."
            raise ValueError(msg)
        return {"det": 1, "nult": int(last_n)}
    return {"det": 1, "date": date_range(start, end)}


def _as_dict(payload: object, function: str) -> dict[str, Any]:
    """
    This function returns an answer that must be one object (unwrapping a list of one).

    Args:
        payload (object): The decoded answer.
        function (str): The function called, for the message.

    Returns:
        dict[str, Any]: The object.

    Raises:
        ValueError: If the answer holds no object.
    """
    node = payload[0] if isinstance(payload, list) and payload else payload
    if not isinstance(node, dict):
        msg = f"INE's {function} answer holds no object: {str(payload)[:200]!r}"
        # A malformed answer is a ValueError throughout the package.
        raise ValueError(msg)  # ruff: ignore[type-check-without-type-error]
    return node


def as_polars_frame(frame: pd.DataFrame) -> pl.DataFrame:
    """
    This function converts a result to polars, importing polars only now.

    Args:
        frame (pd.DataFrame): The pandas result.

    Returns:
        pl.DataFrame: The same data in polars; an ``ImportError`` naming the
        ``polars`` extra is raised when polars is missing.
    """
    return as_polars(frame, _DIST)
