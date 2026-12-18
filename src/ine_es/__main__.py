"""
This module is the entry point, so that ``python -m ine_es`` works.

Delegates to :func:`ine_es.cli.cli`, the Fire-generated command line, as the
``ine-es`` command installed by the package does.
"""

from ine_es.cli import cli  # For the command line it runs

if __name__ == "__main__":
    cli()
