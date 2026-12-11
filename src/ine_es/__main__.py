"""Module entry point, so that ``python -m ine_es`` works.

Delegates to :func:`ine_es.cli.main`, the Fire-generated command line, as the
``ine-es`` command installed by the package does.
"""

from __future__ import annotations

from ine_es.cli import main

__all__ = ["main"]

if __name__ == "__main__":
    main()
