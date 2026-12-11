"""Reusable Python client for the Statistics Spain (INE) JSON API (Tempus3).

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
  to Madrid time first.
* An unknown series or operation answers HTTP 500 (or an empty 200), an
  unknown table HTTP 404, an unknown function a plain-text 200. HTTP 500 is
  therefore not retried; the other failures become ``ValueError`` or
  ``requests.HTTPError`` with a readable message.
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

from __future__ import annotations

import json
import time
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, overload
from urllib.parse import quote

import pandas as pd
import requests
from wrapkit.cache import DiskCache, resolve_cache_dir
from wrapkit.frames import as_polars, empty_tidy, period_end, period_start, snake
from wrapkit.frames import tidy_frame as _tidy_frame
from wrapkit.http import RateLimit, RetryPolicy, Throttle, get_with_retries, user_agent
from wrapkit.incremental import read_existing, select_new, upsert
from wrapkit.io import write_frame
from wrapkit.log import loggable, package_logger

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from datetime import date

    import polars as pl
    from wrapkit.cache import CacheDir
    from wrapkit.io import FrameFormat

# Server-side ``tv`` filters: ``{variable_id: value_id or [value_ids]}``, a
# sequence of ``"variable_id:value_id"`` texts, one comma-separated text, or
# ``None``. Mapping keys are invariant, hence one member per key type.
type Filters = (
    Mapping[int, object]
    | Mapping[str, object]
    | Mapping[str | int, object]
    | str
    | Sequence[str]
    | None
)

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

# Browser-like User-Agent naming this project.
_USER_AGENT = user_agent(_DIST, "0.1", "https://github.com/hmorao95/ine-es-client")

# INE's dates are midnight, Madrid time.
_TZ = "Europe/Madrid"

# Seconds a cached answer stays fresh by default.
_CACHE_TTL = 3600.0

# Statuses retried. HTTP 500 is left out on purpose: INE answers 500 for an
# unknown series or operation code, and retrying it only delays the error.
_RETRY_STATUSES = frozenset({429, 502, 503, 504})

# English names for INE's response fields. Anything not listed is snake_cased.
_FIELDS = {
    "Id": "id",
    "COD": "series",
    "Cod_IOE": "ioe_code",
    "Codigo": "code",
    "Nombre": "name",
    "Descripcion": "description",
    "Url": "url",
    "Abrev": "abbreviation",
    "Factor": "factor",
    "Decimales": "decimals",
    "Fecha": "date",
    "Anyo": "year",
    "FK_Operacion": "operation_id",
    "FK_Periodicidad": "periodicity_id",
    "FK_Publicacion": "publication_id",
    "FK_Clasificacion": "classification_id",
    "FK_Escala": "scale_id",
    "FK_Unidad": "unit_id",
    "FK_Variable": "variable_id",
    "FK_Periodo": "period_id",
    "FK_Periodo_ini": "first_period_id",
    "Anyo_Periodo_ini": "first_year",
    "FK_Periodo_fin": "last_period_id",
    "Anyo_Periodo_fin": "last_year",
    "FechaRef_fin": "reference_end",
    "Ultima_Modificacion": "last_modified",
    "FK_JerarquiaPadres": "parent_ids",
    "FK_PubFechaAct": "last_publication_date_id",
}

# Columns of the default (long) data frame, in order.
_DATA_COLUMNS = {
    "series": "string",
    "series_name": "string",
    "date": "datetime64[ns]",
    "year": "Int64",
    "period_id": "Int64",
    "data_type_id": "Int64",
    "value": "float64",
    "secret": "bool",
    "unit": "string",
    "scale": "string",
    "scale_factor": "float64",
}

# The dimensions of the tidy shape.
_TIDY_DIMS = ("series", "series_name")

# The row key of either shape, for incremental updates.
_KEY = ["series", "date"]

# Columns compared for revisions: tidy shape, then default shape.
_TIDY_VALUES = ["value", "unit"]
_DATA_VALUES = ["value", "secret", "data_type_id", "unit", "scale"]

# Numeric columns of the default shape, parsed back from a stored CSV.
_NUMERIC = ("year", "period_id", "data_type_id", "value", "scale_factor")

# Output formats of ``write``, by name.
_FORMATS: tuple[FrameFormat, ...] = ("csv", "excel", "parquet", "json")


# --------------------------------------------------------------------------- #
# Metadata classes
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Operation:
    """A statistical operation (``OPERACION``), such as the CPI.

    Attributes:
        id (int): Tempus3 numeric id (``25``).
        code (str): Tempus3 alphabetic code (``IPC``).
        ioe_code (str | None): Code in the Inventory of Statistical Operations
            (``30138``); the API also accepts it as ``IOE30138``.
        name (str): The operation's name.
        description (str | None): What the operation measures.
        url (str | None): Its INEbase page, relative to https://www.ine.es.
    """

    id: int
    code: str
    ioe_code: str | None
    name: str
    description: str | None = None
    url: str | None = None


@dataclass(frozen=True)
class SeriesInfo:
    """A series' description (``SERIE`` with friendly names and metadata).

    Attributes:
        code (str): The series code (``IPC251856``).
        name (str): Its name.
        operation (str | None): The operation it belongs to.
        periodicity (str | None): ``Monthly``, ``Quarterly``, ...
        publication (str | None): The publication it is released in.
        classification (str | None): Base or classification version.
        unit (str | None): Unit of measure.
        scale (str | None): Scale (``Thousands``, ...); ``None`` for units.
        decimals (int | None): Decimals INE shows.
        variables (dict[str, str]): Variable name to value name, the
            combination that defines the series.
    """

    code: str
    name: str
    operation: str | None = None
    periodicity: str | None = None
    publication: str | None = None
    classification: str | None = None
    unit: str | None = None
    scale: str | None = None
    decimals: int | None = None
    variables: dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #


def fold(text: object) -> str:
    """Drop accents and lower-case, for accent-insensitive matching.

    Args:
        text (object): Any value (converted with ``str``).

    Returns:
        str: ``text`` without diacritics, in lower case.
    """
    # NFKD splits each accented letter from its combining mark.
    norm = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in norm if not unicodedata.combining(c)).lower()


def epoch_to_madrid(millis: pd.Series) -> pd.Series:
    """Turn INE ``Fecha`` epochs (milliseconds) into naive Madrid date-times.

    INE stores the local (Madrid) time: a monthly observation for November
    2025 is ``1761951600000``, 2025-10-31 23:00 UTC. Read as UTC the date
    would fall on the previous day; in Madrid time it is 2025-11-01 00:00.

    Args:
        millis (pd.Series): Epochs in milliseconds (missing values allowed).

    Returns:
        pd.Series: ``datetime64[ns]`` values without a time zone.
    """
    stamps = pd.to_datetime(pd.to_numeric(millis), unit="ms", utc=True)
    return stamps.dt.tz_convert(_TZ).dt.tz_localize(None).astype("datetime64[ns]")


def date_range(
    start: str | date | int | None = None, end: str | date | int | None = None
) -> str:
    """Build the ``date`` parameter (``YYYYMMDD:YYYYMMDD``) from two bounds.

    Both bounds are inclusive periods. A start given as a year, quarter or
    month counts from its first day (``2024`` is 2024-01-01); an end given so
    covers the whole period, through its last day (``2024`` is 2024-12-31,
    ``2024-Q2`` and ``2024-06`` are 2024-06-30). A day is that day. An open
    bound stays empty, so ``date_range()`` is ``":"``, the whole series.

    Args:
        start (str | date | int | None): First period, or ``None``.
        end (str | date | int | None): Last period, or ``None``.

    Returns:
        str: The parameter value, such as ``20240101:20241231``.

    Raises:
        ValueError: If a bound cannot be parsed, or ``start`` is after ``end``.
    """
    first = _first_day(start) if start is not None else None
    last = _last_day(end) if end is not None else None
    if first is not None and last is not None and first > last:
        msg = f"start={start!r} is after end={end!r}."
        raise ValueError(msg)
    left = first.strftime("%Y%m%d") if first is not None else ""
    right = last.strftime("%Y%m%d") if last is not None else ""
    return f"{left}:{right}"


def _first_day(value: str | date | int) -> pd.Timestamp:
    """Return the first day of a period bound.

    Args:
        value (str | date | int): A year, quarter, month, day or date.

    Returns:
        pd.Timestamp: The period's first day.
    """
    return period_start(str(value)).normalize()


def _last_day(value: str | date | int) -> pd.Timestamp:
    """Return the last day of a period bound (inclusive).

    Args:
        value (str | date | int): A year, quarter, month, day or date.

    Returns:
        pd.Timestamp: The period's last day; a day bound is that day.
    """
    label = str(value)
    start, after = period_start(label), period_end(label)
    # A year, quarter or month ends just before the next one starts.
    return (after - pd.Timedelta(days=1)) if after > start else after.normalize()


def _clean(value: object) -> object:
    """Strip text values and turn INE's ``"null"`` text into ``None``.

    Args:
        value (object): A field value from a response.

    Returns:
        object: The cleaned value.
    """
    if isinstance(value, str):
        text = value.strip()
        return None if text in {"", "null"} else text
    return value


def _field(name: str) -> str:
    """Return the English column name for an INE response field.

    Args:
        name (str): The field, such as ``FK_Periodicidad``.

    Returns:
        str: Its column name, such as ``periodicity_id``.
    """
    return _FIELDS.get(name) or snake(name, acronyms=True)


def records_frame(records: Iterable[object]) -> pd.DataFrame:
    """Turn a list of INE records into a DataFrame with English column names.

    Text is stripped (INE pads many names with spaces) and ``"null"`` becomes
    missing. Known fields are renamed (``Nombre`` to ``name``, ``FK_Unidad``
    to ``unit_id``, ...); others are snake_cased.

    Args:
        records (Iterable[object]): The answer's items; non-dicts are skipped.

    Returns:
        pd.DataFrame: One row per record, in the API's order.
    """
    rows = [
        {_field(str(k)): _clean(v) for k, v in rec.items()}
        for rec in records
        if isinstance(rec, dict)
    ]
    return pd.DataFrame(rows)


def _search(
    frame: pd.DataFrame, term: str | None, columns: Sequence[str]
) -> pd.DataFrame:
    """Keep the rows whose text columns contain ``term`` (accents and case ignored).

    Args:
        frame (pd.DataFrame): The listing.
        term (str | None): Text to look for; ``None`` or empty keeps every row.
        columns (Sequence[str]): Columns searched, where present.

    Returns:
        pd.DataFrame: The matching rows, with a fresh index.
    """
    if not term or frame.empty:
        return frame
    needle = fold(term)
    hit = pd.Series(data=False, index=frame.index)
    for col in columns:
        if col in frame.columns:
            text = frame[col].astype("string").fillna("").map(fold)
            hit |= text.str.contains(needle, regex=False).astype(bool)
    return frame[hit].reset_index(drop=True)


def tv_params(filters: Filters) -> list[str]:
    """Turn a ``filters`` argument into ``tv`` values (``variable:value``).

    Args:
        filters (Filters): ``{variable_id: value_id}`` (a list of value ids
            repeats the variable), a sequence of ``"variable:value"`` texts,
            one such text with several pairs separated by commas, or ``None``.

    Returns:
        list[str]: One ``variable:value`` text per filter.

    Raises:
        ValueError: If a pair is not ``variable:value``, or a mapping holds an
            empty list.
    """
    if filters is None:
        return []
    pairs: list[str] = []
    if isinstance(filters, Mapping):
        for var, vals in filters.items():
            many = vals if isinstance(vals, (list, tuple, set)) else [vals]
            if not many:
                msg = f"filters[{var!r}] is empty; give at least one value id."
                raise ValueError(msg)
            pairs.extend(f"{var}:{val}" for val in many)
    else:
        items = filters.split(",") if isinstance(filters, str) else list(filters)
        pairs = [str(item).strip() for item in items if str(item).strip()]
    for pair in pairs:
        var, sep, _ = pair.partition(":")
        if not sep or not var.strip():
            msg = f"filter {pair!r} is not 'variable_id:value_id'."
            raise ValueError(msg)
    return pairs


def _codes(codes: str | Iterable[str]) -> list[str]:
    """Normalise one series code, a comma-separated list, or an iterable.

    Args:
        codes (str | Iterable[str]): The codes.

    Returns:
        list[str]: Each code stripped, empties dropped, order kept.

    Raises:
        ValueError: If no code is left.
    """
    items = codes.split(",") if isinstance(codes, str) else [str(c) for c in codes]
    out = [c.strip() for c in items if c.strip()]
    if not out:
        msg = "give at least one series code, such as IPC251856."
        raise ValueError(msg)
    return out


def is_table_id(code: object) -> bool:
    """Tell a table id (digits only, ``50902``) from a series code.

    Args:
        code (object): A table id or a series code.

    Returns:
        bool: True for a table id.
    """
    return str(code).strip().isdigit()


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #


class INEClient:  # ruff: ignore[too-many-public-methods] - one method per INE function
    """HTTP client for INE's JSON API (Tempus3), with an optional disk cache.

    Every request goes through :meth:`_get`: answers are read from the disk
    cache when one is set and the answer is fresh, otherwise fetched with retries (429 and 502-504, with
    exponential backoff and ``Retry-After`` honoured) and at most
    :data:`RATE_LIMIT` requests per second, a budget every client in the
    process shares.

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
        timeout (tuple[float, float]): Connect and read timeouts in seconds.
        max_retries (int): Retries of a transient failure.
        backoff (float): First retry wait in seconds, doubled each retry.
        session (requests.Session | None): A session to reuse; one with this
            package's User-Agent is made when ``None``.

    Raises:
        ValueError: If ``lang`` is not ``ES`` or ``EN``.
        RateLimitError: If ``requests_per_second`` exceeds :data:`RATE_LIMIT`.
    """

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
        """Store the settings, open the cache and set up the session."""
        self.lang = _lang(lang)
        self.timeout = timeout
        self.cache = DiskCache(
            resolve_cache_dir(cache_dir, "ine_es"), cache_ttl, logger=logger
        )
        if session is None:
            session = requests.Session()
            session.headers["User-Agent"] = _USER_AGENT
        self.session = session
        self.retry = RetryPolicy(
            max_retries=max_retries, statuses=_RETRY_STATUSES, backoff=backoff
        )
        # Keyed by host: every client in the process shares one budget.
        self.throttle = Throttle(
            requests_per_second, logger, limit=RATE_LIMIT, key=_HOST
        )

    # -- HTTP ------------------------------------------------------------- #

    def _get(
        self,
        function: str,
        item: object = None,
        params: Mapping[str, Any] | None = None,
        *,
        lang: str | None = None,
    ) -> Any:  # ruff: ignore[any-type] - decoded JSON
        """GET one API function and return its decoded JSON (cached).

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
                function).
        """
        path = f"{_lang(lang or self.lang)}/{function}"
        if item is not None:
            # Two-part inputs (variable/operation) keep their slash.
            path += "/" + quote(str(item).strip(), safe="/")
        url = f"{BASE_URL}/{path}"
        pairs = _pairs(params)
        hit, payload = self.cache.get(url, pairs)
        if hit:
            return payload
        logger.debug("GET %s %s", path, loggable(pairs, ()))
        started = time.monotonic()
        resp = get_with_retries(
            self.session,
            url,
            policy=self.retry,
            throttle=self.throttle,
            logger=logger,
            label=path,
            params=pairs,
            timeout=self.timeout,
        )
        logger.debug(
            "HTTP %s for %s in %.2fs",
            resp.status_code,
            path,
            time.monotonic() - started,
        )
        if resp.status_code >= 400:  # ruff: ignore[magic-value-comparison] - HTTP errors
            msg = (
                f"INE answered HTTP {resp.status_code} for {path}; it answers "
                "404 or 500 for an unknown table, series or operation code."
            )
            raise requests.HTTPError(msg, response=resp)
        # The API declares UTF-8, but force it so accents never break.
        resp.encoding = "utf-8"
        text = resp.text.strip()
        if not text:
            msg = f"INE returned an empty answer for {path}; is the code right?"
            raise ValueError(msg)
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            msg = f"INE returned no JSON for {path}: {text[:200]!r}"
            raise ValueError(msg) from exc
        self.cache.put(url, pairs, payload)
        return payload

    def _list(
        self,
        function: str,
        item: object = None,
        params: Mapping[str, Any] | None = None,
        *,
        lang: str | None = None,
    ) -> pd.DataFrame:
        """GET a listing function and return it as a frame (see :func:`records_frame`).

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
        """Call any API function and return the decoded JSON as it comes.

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
        """List the statistical operations available (``OPERACIONES_DISPONIBLES``).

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
        """Describe one operation (``OPERACION``).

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
        """List the tables of an operation (``TABLAS_OPERACION``).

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
        """List the selection groups that define a table (``GRUPOS_TABLA``).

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
        """List the values of one group of a table (``VALORES_GRUPOSTABLA``).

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
        """List the series of a table (``SERIES_TABLA``), optionally filtered.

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
        """List the series of an operation, one page at a time (``SERIES_OPERACION``).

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
        """Describe a series (``SERIE`` with friendly names and metadata).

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
        """List the variable values that define a series (``VALORES_SERIE``).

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
        """List variables: all of them, or those of one operation.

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
        """List the values of a variable, optionally within one operation.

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
        """List the units of measure (``UNIDADES``).

        Args:
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``name``, ``code`` and ``abbreviation``.
        """
        return self._list("UNIDADES", lang=lang)

    def scales(self, *, lang: str | None = None) -> pd.DataFrame:
        """List the scales (``ESCALAS``): the power of ten a value is given in.

        Args:
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``name``, ``factor`` (such as
            ``1E3``), ``code`` and ``abbreviation``.
        """
        return self._list("ESCALAS", lang=lang)

    def periodicities(self, *, lang: str | None = None) -> pd.DataFrame:
        """List the periodicities (``PERIODICIDADES``): monthly is 1, annual 12.

        Args:
            lang (str | None): Language; the client's when ``None``.

        Returns:
            pd.DataFrame: Columns ``id``, ``name`` and ``code``.
        """
        return self._list("PERIODICIDADES", lang=lang)

    def publications(
        self, operation: str | int | None = None, *, lang: str | None = None
    ) -> pd.DataFrame:
        """List publications: all, or those of one operation.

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
        """List the release dates of a publication (``PUBLICACIONFECHA_PUBLICACION``).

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
        """Fetch one or more series (``DATOS_SERIE``), one request per series.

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
        """Fetch every series of a table (``DATOS_TABLA``) in one request.

        The default shape has one row per series and period, oldest first
        within each series, with the columns ``series`` (code),
        ``series_name``, ``date`` (the period's first day), ``year``,
        ``period_id`` (INE's period: 1-12 months, 19-22 quarters, ...),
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
        """Fetch a table (an id of digits only) or series (any other code).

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
        """Fetch a table or series as a pandas frame (see :meth:`data`).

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
        """Implement :meth:`series` in pandas (see the arguments there).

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
        """Implement :meth:`table` in pandas (see the arguments there).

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
        """Fetch a table or series and write it to a file.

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
        """Fetch a table or series and write it to CSV.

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
        """Fetch a table or series and write it to an Excel sheet named ``data``.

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
        """Fetch a table or series and write it to Parquet.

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
        """Fetch a table or series and write it to JSON (a list of records).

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
        """Fetch only what an earlier extract is missing.

        Given what was fetched before (a frame, or the path of a CSV written
        by this client), fetch the data again and return only the rows that
        are new: new periods and new series. With ``include_revisions`` (the
        default) rows whose value, unit or status INE has since revised come
        back too. It is the file-free half of :meth:`update_csv`.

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
        """Keep a CSV current: append new rows, overwrite revised ones.

        The first run writes the whole extract (no file is created when there
        is no data). Later runs fetch it again and upsert on the row key
        (``series`` and ``date``): new observations are appended, revised
        values replace stored ones, and history the fetch no longer covers is
        kept. An unchanged file is left untouched.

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
        if not path.exists() or path.stat().st_size == 0:
            if fresh.empty:
                logger.warning("No data: %s was not created", path)
                return fresh
            write_frame(fresh, path, "csv")
            logger.info("Created %s with %d rows", path, len(fresh))
            return fresh
        stored = _stored(path, fresh)
        changed = select_new(fresh, stored, _KEY, _value_columns(fresh))
        if changed.empty:
            logger.info("%s is already up to date", path)
            return changed
        merged = upsert(stored, fresh, _KEY, date_cols=("date",))
        write_frame(merged, path, "csv")
        logger.info(
            "Upserted %d new/revised rows into %s (%d rows in all)",
            len(changed),
            path,
            len(merged),
        )
        return changed


# --------------------------------------------------------------------------- #
# Module helpers
# --------------------------------------------------------------------------- #


def _lang(lang: str) -> str:
    """Check and normalise a language.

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
    """Turn query parameters into (name, value) pairs; a list repeats its name.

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
    """Build the parameters of a data request.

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


def _as_list(payload: object) -> list[Any]:
    """Normalise an answer to a list (a lone object becomes one item).

    Args:
        payload (object): The decoded answer.

    Returns:
        list[Any]: The items; empty for ``None``.
    """
    if payload is None:
        return []
    return payload if isinstance(payload, list) else [payload]


def _as_dict(payload: object, function: str) -> dict[str, Any]:
    """Return an answer that must be one object (unwrapping a list of one).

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


def _text(value: object) -> str | None:
    """Return a cleaned text field, or ``None`` when blank.

    Args:
        value (object): A field value.

    Returns:
        str | None: The stripped text, or ``None``.
    """
    cleaned = _clean(value)
    return None if cleaned is None else str(cleaned)


def _named(node: object) -> tuple[str | None, str | None]:
    """Return the name and factor of an inline ``Unidad`` or ``Escala`` object.

    Args:
        node (object): The object (``det=1``), or anything else.

    Returns:
        tuple[str | None, str | None]: Its name and ``Factor``, each ``None``
        when blank or absent.
    """
    if not isinstance(node, dict):
        return None, None
    return _text(node.get("Nombre")), _text(node.get("Factor"))


def observations_frame(payloads: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """Flatten ``DATOS_SERIE`` / ``DATOS_TABLA`` answers into the default shape.

    Each series keeps its place; its observations are sorted by date. Secret
    cells get ``value`` NaN (INE sends ``null``; any number is dropped too).

    Args:
        payloads (Iterable[Mapping[str, Any]]): One object per series, with
            ``COD``, ``Nombre``, ``Unidad``/``Escala`` (``det=1``) and ``Data``.

    Returns:
        pd.DataFrame: The columns documented in :meth:`INEClient.table`.
    """
    frames: list[pd.DataFrame] = []
    for node in payloads:
        data = [d for d in _as_list(node.get("Data")) if isinstance(d, dict)]
        if not data:
            continue
        unit, _ = _named(node.get("Unidad"))
        scale, factor = _named(node.get("Escala"))
        obs = pd.DataFrame(data)
        secret = (
            obs["Secreto"].fillna(value=False).astype(bool)
            if "Secreto" in obs.columns
            else pd.Series(data=False, index=obs.index)
        )
        raw = (
            obs["Valor"]
            if "Valor" in obs.columns
            else pd.Series(index=obs.index, dtype="float64")
        )
        value = pd.to_numeric(raw, errors="coerce").astype("float64")
        frame = pd.DataFrame(
            {
                "series": str(node.get("COD") or ""),
                "series_name": _text(node.get("Nombre")),
                "date": epoch_to_madrid(obs["Fecha"]).dt.normalize(),
                "year": obs.get("Anyo"),
                "period_id": obs.get("FK_Periodo"),
                "data_type_id": obs.get("FK_TipoDato"),
                "value": value.mask(secret),
                "secret": secret,
                "unit": unit,
                "scale": scale,
                "scale_factor": float(factor) if factor else 1.0,
            }
        )
        frames.append(frame.sort_values("date", kind="stable"))
    if not frames:
        return pd.DataFrame({c: pd.Series(dtype=t) for c, t in _DATA_COLUMNS.items()})
    out = pd.concat(frames, ignore_index=True)
    return out.astype(_DATA_COLUMNS)


def to_tidy(frame: pd.DataFrame) -> pd.DataFrame:
    """Convert the default shape into the tidy shape shared by the wrappers.

    Args:
        frame (pd.DataFrame): The output of :func:`observations_frame`.

    Returns:
        pd.DataFrame: ``date``, ``series``, ``series_name``, ``value``,
        ``unit`` (with the scale in brackets when there is one).
    """
    if frame.empty:
        return empty_tidy(_TIDY_DIMS)
    unit = frame["unit"].astype("string")
    scale = frame["scale"].astype("string")
    has_scale = scale.notna().to_numpy()
    # "Persons (Thousands)": the scale qualifies the unit; units alone stay as they are.
    label = unit.fillna("") + " (" + scale.fillna("") + ")"
    combined = unit.where(~has_scale, label.str.strip())
    tidy = pd.DataFrame(
        {
            "date": frame["date"],
            "series": frame["series"],
            "series_name": frame["series_name"],
            "value": frame["value"],
            "unit": combined,
        }
    )
    return _tidy_frame(tidy, _TIDY_DIMS)


def as_polars_frame(frame: pd.DataFrame) -> pl.DataFrame:
    """Convert a result to polars, importing polars only now.

    Args:
        frame (pd.DataFrame): The pandas result.

    Returns:
        pl.DataFrame: The same data in polars; an ``ImportError`` naming the
        ``polars`` extra is raised when polars is missing.
    """
    return as_polars(frame, _DIST)


def _value_columns(frame: pd.DataFrame) -> list[str]:
    """Return the columns compared for revisions in either shape.

    Args:
        frame (pd.DataFrame): A fresh extract.

    Returns:
        list[str]: The value columns present in ``frame``.
    """
    wanted = _DATA_VALUES if "secret" in frame.columns else _TIDY_VALUES
    return [c for c in wanted if c in frame.columns]


def _stored(existing: pd.DataFrame | str | Path, fresh: pd.DataFrame) -> pd.DataFrame:
    """Read an earlier extract and give its columns the fresh extract's types.

    A CSV is read as text (wrapkit), so ``secret`` comes back as ``"True"``
    and ids as text; those are turned back into booleans and numbers so that
    an unchanged row never counts as revised.

    Args:
        existing (pd.DataFrame | str | Path): The earlier extract or a CSV.
        fresh (pd.DataFrame): The fresh extract (gives the columns and types).

    Returns:
        pd.DataFrame: A comparable copy; empty when there is none.
    """
    numeric = [c for c in (*_NUMERIC,) if c in fresh.columns]
    stored = read_existing(existing, fresh, numeric)
    if "secret" in stored.columns:
        flags = stored["secret"].astype("string").str.strip().str.lower()
        stored["secret"] = flags.eq("true").fillna(value=False).astype(bool)
    return stored
