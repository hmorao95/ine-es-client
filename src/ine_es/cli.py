"""Command line of the :mod:`ine_es` package, generated with python-fire.

Each public method of :class:`_Cli` is a subcommand. Listings come back as
text (Fire prints them); writing a file returns a status line. A bare file
name is written under ``outputs/``.

Examples::

    ine-es operations --search "price index"
    ine-es tables IPC --search ecoicop
    ine-es table-groups 50913
    ine-es table-group-values 50913 110924
    ine-es series-info IPC251856
    ine-es data IPC251856 --start 2020 --end 2024
    ine-es data IPC251856,IPC251852 --last-n 12 --tidy
    ine-es data 50902 --filters 762:304092 --last-n 3 --out cpi.xlsx
    ine-es update-csv cpi.csv 50902 --filters 762:304092
    ine-es units --lang EN
    ine-es data IPC251856 --last-n 5 --log-level debug
    python -m ine_es --help
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import requests
from wrapkit.cli import as_text, resolve_out, run, set_parse_fns
from wrapkit.io import write_frame
from wrapkit.log import LOG_LEVELS, configure_logging, package_logger

from ine_es.client import DEFAULT_LANG, INEClient

if TYPE_CHECKING:
    import pandas as pd

    from ine_es.client import Operation, SeriesInfo

# The client's logger (``ine_es``): the CLI attaches its handlers to it.
_log = package_logger("ine_es")

# Marks the handlers the CLI installs, so reconfiguring replaces them.
_CLI_HANDLER_FLAG = "_ine_es_cli_handler"

# Boolean flags pinned to True wherever they appear (see wrapkit.cli).
_BOOL_FLAGS = ("tidy", "no_cache")

# Arguments passed on exactly as typed: Fire would make 50902 an int and
# "762:304092" stays text anyway, but a code such as 00 must keep its zeros.
_RAW_TEXT_ARGS = (
    "code",
    "operation",
    "table",
    "group",
    "variable",
    "publication",
    "search",
    "filters",
    "start",
    "end",
)

# Extensions ``--out`` accepts.
_SUFFIXES = (".csv", ".xlsx", ".parquet", ".json")

# Columns left out of the printed operations list (the descriptions are long).
_LONG_COLUMNS = ("description", "url")


def _configure_logging(level: str = "INFO", log_file: str | None = None) -> None:
    """Attach the console (and, if asked, file) handlers to the package logger.

    Only the command line calls this; the library never configures logging.
    The console gets colored records on stderr, so stdout keeps only the
    command's output. The file, if given, gets every record down to DEBUG.

    Args:
        level (str): Console threshold: ``DEBUG``, ``INFO`` (default),
            ``WARNING`` or ``ERROR`` (any case).
        log_file (str | None): A log file to append to, or ``None``.

    Raises:
        ValueError: If ``level`` is not one of the accepted names.
    """
    name = str(level).upper()
    if name not in LOG_LEVELS:
        msg = f"log_level must be one of {', '.join(LOG_LEVELS)}, got {level!r}."
        raise ValueError(msg)
    configure_logging(_log, name, log_file, flag=_CLI_HANDLER_FLAG)


def _show(frame: pd.DataFrame, empty: str = "No results.") -> str:
    """Render a frame as a plain table, or a line when it is empty.

    Args:
        frame (pd.DataFrame): The frame.
        empty (str): The text for an empty frame.

    Returns:
        str: The table text.
    """
    if frame.empty:
        return empty
    return frame.to_string(index=False)


def _operation_text(op: Operation) -> str:
    """Format an operation as readable text.

    Args:
        op (Operation): The operation.

    Returns:
        str: Its ids, name, page and description.
    """
    ioe = f"IOE{op.ioe_code}" if op.ioe_code else "no IOE code"
    lines = [
        f"{op.code} (id {op.id}, {ioe}): {op.name}",
        f"url: https://www.ine.es{op.url}" if op.url else "url: -",
    ]
    if op.description:
        lines.extend(["", op.description])
    return "\n".join(lines)


def _series_text(info: SeriesInfo) -> str:
    """Format a series description as readable text.

    Args:
        info (SeriesInfo): The description.

    Returns:
        str: Its name, attributes and defining variable values.
    """
    lines = [
        f"{info.code}: {info.name}",
        f"operation: {info.operation}",
        (
            f"periodicity: {info.periodicity} | unit: {info.unit} | scale: {info.scale or '-'}"
            f" | decimals: {info.decimals}"
        ),
        f"publication: {info.publication} | classification: {info.classification}",
    ]
    lines.extend(f"  {var}: {val}" for var, val in info.variables.items())
    return "\n".join(lines)


def _write(frame: pd.DataFrame, path: Path) -> str:
    """Write a frame by extension through wrapkit and report it.

    Args:
        frame (pd.DataFrame): The data.
        path (Path): ``.csv``, ``.xlsx``, ``.parquet`` or ``.json``.

    Returns:
        str: A status line with the row count and the path.

    Raises:
        ValueError: If the extension is not supported.
    """
    if path.suffix.lower() not in _SUFFIXES:
        msg = f"unsupported extension {path.suffix!r}; use {', '.join(_SUFFIXES)}."
        raise ValueError(msg)
    write_frame(frame, path)
    return f"Wrote {len(frame):,} rows to {path}"


class _Cli:
    """Command-line facade over :class:`INEClient`, exposed through Fire.

    The ``__init__`` parameters are global flags, accepted with any
    subcommand (before or after it).

    Args:
        lang (str): Response language, ``ES`` (default) or ``EN``.
        log_level (str): Console log level: ``DEBUG``, ``INFO`` (default),
            ``WARNING`` or ``ERROR``. Logs go to stderr.
        log_file (str | None): Also append a full DEBUG log here; a bare name
            goes under ``outputs/``.
        cache_dir (str | None): Cache answers on disk in this folder (off by
            default).
        no_cache (bool): Use no cache, even with ``--cache-dir``.
    """

    def __init__(
        self,
        lang: str = DEFAULT_LANG,
        log_level: str = "INFO",
        log_file: str | None = None,
        cache_dir: str | None = None,
        no_cache: bool = False,
    ) -> None:
        """Configure logging and build the client (tests replace ``_ine``)."""
        _configure_logging(
            str(log_level), resolve_out(str(log_file)) if log_file else None
        )
        cache = str(cache_dir) if cache_dir and not no_cache else None
        self._ine = INEClient(lang=str(lang), cache_dir=cache)

    def operations(self, search: str | None = None) -> str:
        """List the statistical operations (code, ids and name).

        Args:
            search (str | None): Keep operations whose name or code contains
                this text (accents and case ignored).

        Returns:
            str: The table.
        """
        frame = self._ine.operations(as_text(search))
        return _show(frame.drop(columns=list(_LONG_COLUMNS), errors="ignore"))

    def operation(self, code: str) -> str:
        """Describe one operation.

        Args:
            code (str): ``IPC``, ``25`` or ``IOE30138``.

        Returns:
            str: Its ids, name, page and description.
        """
        return _operation_text(self._ine.operation(str(code)))

    def tables(self, operation: str, search: str | None = None) -> str:
        """List the tables of an operation.

        Args:
            operation (str): ``IPC``, ``25`` or ``IOE30138``.
            search (str | None): Keep tables whose name contains this text.

        Returns:
            str: The table list.
        """
        return _show(self._ine.tables(str(operation), as_text(search)))

    def table_groups(self, table: str) -> str:
        """List the selection groups of a table.

        Args:
            table (str): The table id.

        Returns:
            str: The groups.
        """
        return _show(self._ine.table_groups(str(table)))

    def table_group_values(self, table: str, group: str) -> str:
        """List the values of one group of a table (``variable_id:id`` filters).

        Args:
            table (str): The table id.
            group (str): The group id.

        Returns:
            str: The values.
        """
        return _show(self._ine.table_group_values(str(table), str(group)))

    def table_series(self, table: str, filters: str | None = None) -> str:
        """List the series of a table.

        Args:
            table (str): The table id.
            filters (str | None): ``variable:value`` pairs, comma-separated.

        Returns:
            str: The series.
        """
        return _show(self._ine.table_series(str(table), as_text(filters)))

    def operation_series(self, operation: str, page: int = 1) -> str:
        """List one page of the series of an operation.

        Args:
            operation (str): ``IPC``, ``25`` or ``IOE30138``.
            page (int): The page, from 1.

        Returns:
            str: The series.
        """
        return _show(self._ine.operation_series(str(operation), int(page)))

    def series_info(self, code: str) -> str:
        """Describe a series: name, unit, periodicity and defining values.

        Args:
            code (str): The series code, such as ``IPC251856``.

        Returns:
            str: The description.
        """
        return _series_text(self._ine.series_info(str(code)))

    def variables(self, operation: str | None = None, search: str | None = None) -> str:
        """List variables, all or those of one operation.

        Args:
            operation (str | None): An operation, or none for all variables.
            search (str | None): Keep variables whose name contains this text.

        Returns:
            str: The variables.
        """
        return _show(self._ine.variables(as_text(operation), as_text(search)))

    def variable_values(self, variable: str, operation: str | None = None) -> str:
        """List the values of a variable, optionally within one operation.

        Args:
            variable (str): The variable id.
            operation (str | None): Restrict to this operation.

        Returns:
            str: The values.
        """
        return _show(self._ine.variable_values(str(variable), as_text(operation)))

    def units(self) -> str:
        """List the units of measure.

        Returns:
            str: The units.
        """
        return _show(self._ine.units())

    def scales(self) -> str:
        """List the scales.

        Returns:
            str: The scales.
        """
        return _show(self._ine.scales())

    def periodicities(self) -> str:
        """List the periodicities.

        Returns:
            str: The periodicities.
        """
        return _show(self._ine.periodicities())

    def publications(self, operation: str | None = None) -> str:
        """List publications, all or those of one operation.

        Args:
            operation (str | None): An operation, or none for all.

        Returns:
            str: The publications.
        """
        return _show(self._ine.publications(as_text(operation)))

    def publication_dates(self, publication: str) -> str:
        """List the release dates of a publication.

        Args:
            publication (str): The publication id.

        Returns:
            str: The dates.
        """
        return _show(self._ine.publication_dates(str(publication)))

    # Each option maps to a client argument; Fire needs them as parameters.
    # ruff: ignore[too-many-parameters, too-many-positional-parameters]
    def data(
        self,
        code: str,
        start: str | None = None,
        end: str | None = None,
        last_n: int | None = None,
        filters: str | None = None,
        out: str | None = None,
        tidy: bool = False,
    ) -> str:
        """Fetch a table (digits only) or series; print it or write a file.

        Args:
            code (str): A table id (``50902``) or series codes, comma-separated.
            start (str | None): First period, inclusive (``2020``, ``2020-06``).
            end (str | None): Last period, inclusive; a year or month covers
                the whole period.
            last_n (int | None): Only the last n periods.
            filters (str | None): Table filters, ``variable:value`` pairs
                separated by commas.
            out (str | None): ``.csv``, ``.xlsx``, ``.parquet`` or ``.json``;
                a bare name goes under ``outputs/``. Printed when omitted.
            tidy (bool): Use the shared tidy shape.

        Returns:
            str: The table, or a status line when a file was written.
        """
        frame = self._ine.data(
            str(code),
            filters=as_text(filters),
            start=as_text(start),
            end=as_text(end),
            last_n=None if last_n is None else int(last_n),
            tidy=bool(tidy),
        )
        if out is None:
            return _show(frame, "No data.")
        return _write(frame, Path(resolve_out(str(out))))

    # Each option maps to a client argument; Fire needs them as parameters.
    def update_csv(
        self,
        path: str,
        code: str,
        start: str | None = None,
        end: str | None = None,
        filters: str | None = None,
        tidy: bool = False,
    ) -> str:
        """Create or incrementally update a CSV (new and revised rows).

        Args:
            path (str): The CSV; a bare name goes under ``outputs/``.
            code (str): A table id or series codes, comma-separated.
            start (str | None): First period, inclusive.
            end (str | None): Last period, inclusive.
            filters (str | None): Table filters, ``variable:value`` pairs.
            tidy (bool): Keep the file in the tidy shape (always the same
                shape for one file).

        Returns:
            str: A status line with the number of rows added or revised.
        """
        target = resolve_out(str(path))
        options = {"start": as_text(start), "end": as_text(end), "tidy": bool(tidy)}
        if filters is not None:
            options["filters"] = as_text(filters)
        changed = self._ine.update_csv(target, str(code), **options)
        return f"{len(changed):,} new/revised rows -> {target}"


def _keep_codes_as_text() -> None:
    """Make Fire pass code-like arguments on exactly as typed.

    Registers ``str`` as Fire's parse function for every parameter in
    :data:`_RAW_TEXT_ARGS`, on each subcommand that has it. Fire keeps this on
    the methods, so calling it again is harmless; :func:`main` calls it, and
    so do the tests that drive Fire directly.
    """
    set_parse_fns(_Cli, dict.fromkeys(_RAW_TEXT_ARGS, str))


def main(argv: list[str] | None = None) -> None:
    """Run the ``ine-es`` command (the Fire-generated CLI).

    An expected error (bad argument, unknown code, HTTP failure, unwritable
    file) prints one ``Error: ...`` line on stderr and exits with code 1; the
    traceback goes to the log (``--log-level debug`` or ``--log-file``).
    ``--tidy`` and ``--no-cache`` work in any position.

    Args:
        argv (list[str] | None): The arguments; ``sys.argv[1:]`` when ``None``.
    """
    _keep_codes_as_text()
    run(
        _Cli,
        name="ine-es",
        logger=_log,
        expected=(ValueError, OSError, requests.RequestException),
        argv=argv,
        bool_flags=_BOOL_FLAGS,
    )
