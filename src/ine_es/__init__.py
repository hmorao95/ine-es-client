"""This module exposes the Python client for the Statistics Spain (INE) JSON API."""

from __future__ import annotations  # For postponed evaluation of annotations

# `main` stays the exported name (``from ine_es import main``); the function
# is now `cli`, the target of the ``ine-es`` command.
from ine_es.cli import cli as main  # For re-exporting the command line as main

# Re-export the public surface, so `from ine_es import INEClient` works without
# reaching into the submodules.
from ine_es.client import (
    BASE_URL,  # For re-exporting the API base URL
    DEFAULT_LANG,  # For re-exporting the default language
    LANGUAGES,  # For re-exporting the supported languages
    RATE_LIMIT,  # For re-exporting the request limit
    INEClient,  # For re-exporting the client
)
from ine_es.models import Operation, SeriesInfo  # For re-exporting the metadata records
from ine_es.parsing import fold, is_table_id  # For re-exporting the text helpers
from ine_es.periods import date_range, epoch_to_madrid  # For re-exporting date helpers

# Keep in step with [project.version] in pyproject.toml and CITATION.cff.
__version__ = "0.4.0"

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
