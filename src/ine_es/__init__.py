"""Python client for the Statistics Spain (INE) JSON API."""

from __future__ import annotations

from ine_es.cli import main

# Re-export the public surface, so `from ine_es import INEClient` works without
# reaching into the submodules.
from ine_es.client import (
    BASE_URL,
    DEFAULT_LANG,
    LANGUAGES,
    RATE_LIMIT,
    INEClient,
    Operation,
    SeriesInfo,
    date_range,
    epoch_to_madrid,
    fold,
    is_table_id,
)

# Keep in step with [project.version] in pyproject.toml and CITATION.cff.
__version__ = "0.1.0"

# __all__ defines the supported API and what `from ine_es import *` exposes.
__all__ = [
    "BASE_URL",
    "DEFAULT_LANG",
    "LANGUAGES",
    "RATE_LIMIT",
    "INEClient",
    "Operation",
    "SeriesInfo",
    "__version__",
    "date_range",
    "epoch_to_madrid",
    "fold",
    "is_table_id",
    "main",
]
