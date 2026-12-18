"""
This module parses INE answers and arguments: records, filters, codes, text.

Pure helpers, with no HTTP.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import unicodedata  # For dropping accents before matching
from collections.abc import Mapping  # For the filters type alias
from typing import TYPE_CHECKING, Any  # For type-only imports and JSON values

import pandas as pd  # For the record frames
from wrapkit.frames import snake  # For snake_case column names

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence  # For record and column type hints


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


def fold(text: object) -> str:
    """
    This function drops accents and lower-cases, for accent-insensitive matching.

    Args:
        text (object): Any value (converted with ``str``).

    Returns:
        str: ``text`` without diacritics, in lower case.
    """
    # NFKD splits each accented letter from its combining mark.
    norm = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in norm if not unicodedata.combining(c)).lower()


def _clean(value: object) -> object:
    """
    This function strips text values and turns INE's ``"null"`` text into ``None``.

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
    """
    This function returns the English column name for an INE response field.

    Args:
        name (str): The field, such as ``FK_Periodicidad``.

    Returns:
        str: Its column name, such as ``periodicity_id``.
    """
    return _FIELDS.get(name) or snake(name, acronyms=True)


def records_frame(records: Iterable[object]) -> pd.DataFrame:
    """
    This function turns a list of INE records into a DataFrame with English column names.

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
    """
    This function keeps the rows whose text columns contain ``term`` (accents and case ignored).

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
    """
    This function turns a ``filters`` argument into ``tv`` values (``variable:value``).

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
    """
    This function normalises one series code, a comma-separated list, or an iterable.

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
    """
    This function tells a table id (digits only, ``50902``) from a series code.

    Args:
        code (object): A table id or a series code.

    Returns:
        bool: True for a table id.
    """
    return str(code).strip().isdigit()


def _as_list(payload: object) -> list[Any]:
    """
    This function normalises an answer to a list (a lone object becomes one item).

    Args:
        payload (object): The decoded answer.

    Returns:
        list[Any]: The items; empty for ``None``.
    """
    if payload is None:
        return []
    return payload if isinstance(payload, list) else [payload]


def _text(value: object) -> str | None:
    """
    This function returns a cleaned text field, or ``None`` when blank.

    Args:
        value (object): A field value.

    Returns:
        str | None: The stripped text, or ``None``.
    """
    cleaned = _clean(value)
    return None if cleaned is None else str(cleaned)


def _named(node: object) -> tuple[str | None, str | None]:
    """
    This function returns the name and factor of an inline ``Unidad`` or ``Escala`` object.

    Args:
        node (object): The object (``det=1``), or anything else.

    Returns:
        tuple[str | None, str | None]: Its name and ``Factor``, each ``None``
        when blank or absent.
    """
    if not isinstance(node, dict):
        return None, None
    return _text(node.get("Nombre")), _text(node.get("Factor"))
