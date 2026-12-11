# CLAUDE.md

This project's agent instructions live in [AGENTS.md](AGENTS.md). Read and follow
them.

@AGENTS.md

Key reminders for this repo:

- Run the full quality gate before committing (see AGENTS.md): ruff,
  ruff-format, codespell, deptry, interrogate, mypy, ty, pytest (which also
  checks the versions agree) and the docs build.
- Branch, open a PR, squash-merge when CI is green.
- Commit as the repository owner.
- Tests never call the INE API; the one live test is marked `live` and
  deselected by default.
- Code identifiers, docstrings and CLI output are in English; INE's function
  names (`DATOS_SERIE`, ...) are kept as INE spells them.
- Write files only through `wrapkit.io.write_frame`.
- Releases bump the version in `pyproject.toml`, `CITATION.cff`, the README
  citation, `ine_es.__version__` and `uv.lock` together.
- Citation and data terms: keep `CITATION.cff`, the README citation and the
  README "Data and terms" section up to date; commit or ship nothing that
  INE's terms forbid redistributing.
