"""
This module builds the data frames from INE observations: default and tidy shapes.

Pure helpers, with no HTTP: flattening ``DATOS_SERIE`` / ``DATOS_TABLA``
answers, the tidy conversion, and reading an earlier extract back for
incremental updates.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING, Any  # For type-only imports and the JSON values

import pandas as pd  # For building the default and tidy frames
from wrapkit.frames import empty_tidy  # For the empty tidy shape
from wrapkit.frames import tidy_frame as _tidy_frame  # For the shared tidy shape
from wrapkit.incremental import read_existing  # For reading an earlier extract

from ine_es.parsing import _as_list, _named, _text  # For parsing the observation nodes
from ine_es.periods import epoch_to_madrid  # For converting Fecha epochs

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping  # For the payload type hints
    from pathlib import Path  # For the earlier extract type hint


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


# Columns compared for revisions: tidy shape, then default shape.
_TIDY_VALUES = ["value", "unit"]


_DATA_VALUES = ["value", "secret", "data_type_id", "unit", "scale"]


# Numeric columns of the default shape, parsed back from a stored CSV.
_NUMERIC = ("year", "period_id", "data_type_id", "value", "scale_factor")


def observations_frame(payloads: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """
    This function flattens ``DATOS_SERIE`` / ``DATOS_TABLA`` answers into the default shape.

    Each series keeps its place; its observations are sorted by date. Secret
    cells get ``value`` NaN (INE sends ``null``; any number is dropped too).

    Args:
        payloads (Iterable[Mapping[str, Any]]): One object per series, with
            ``COD``, ``Nombre``, ``Unidad``/``Escala`` (``det=1``) and ``Data``.

    Returns:
        pd.DataFrame: The columns documented in :meth:`INEClient.table`.

    Raises:
        ValueError: If observations come without ``Fecha``, as in the tables
            INE keeps in PC-Axis files instead of Tempus3.
    """
    frames: list[pd.DataFrame] = []
    for node in payloads:
        data = [d for d in _as_list(node.get("Data")) if isinstance(d, dict)]
        if not data:
            continue
        unit, _ = _named(node.get("Unidad"))
        scale, factor = _named(node.get("Escala"))
        obs = pd.DataFrame(data)
        if "Fecha" not in obs.columns:
            period = _text(data[0].get("NombrePeriodo"))
            msg = (
                f"INE gives no dates (Fecha) for {_text(node.get('Nombre'))!r}, "
                f"only period names such as {period!r}. It is not a table of the "
                "Tempus3 database, the only kind this client turns into rows; "
                'raw("DATOS_TABLA", id, nult=1) returns INE\'s answer as it comes.'
            )
            raise ValueError(msg)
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
    """
    This function converts the default shape into the tidy shape shared by the wrappers.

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


def _value_columns(frame: pd.DataFrame) -> list[str]:
    """
    This function returns the columns compared for revisions in either shape.

    Args:
        frame (pd.DataFrame): A fresh extract.

    Returns:
        list[str]: The value columns present in ``frame``.
    """
    wanted = _DATA_VALUES if "secret" in frame.columns else _TIDY_VALUES
    return [c for c in wanted if c in frame.columns]


def _stored(existing: pd.DataFrame | str | Path, fresh: pd.DataFrame) -> pd.DataFrame:
    """
    This function reads an earlier extract and gives its columns the fresh extract's types.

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
