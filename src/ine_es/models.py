"""This module defines the metadata records of the INE (Spain) API: operations and series."""

from __future__ import annotations  # For postponed evaluation of annotations

from dataclasses import dataclass, field  # For the frozen records and their defaults


@dataclass(frozen=True)
class Operation:
    """
    This class describes a statistical operation (``OPERACION``), such as the CPI.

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
    """
    This class describes a series (``SERIE`` with friendly names and metadata).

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
