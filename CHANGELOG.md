# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- Require wrapkit 0.8 (`wrapkit>=0.8,<0.9`).
- Require wrapkit 0.7 (`wrapkit>=0.7,<0.8`).
- Require wrapkit 0.6 (`wrapkit>=0.6,<0.7`), whose `write_frame`
  refuses Excel output to a `.xls` name instead of writing an `.xlsx`
  workbook under it.
- The documentation is published to GitHub Pages, at
  <https://hmorao95.github.io/ine-es-client/>: the Docs workflow deploys the
  site on pushes to `main` instead of keeping it as a run artifact.
- Code moved to the standard wrapper layout (`cli.py`, `client.py`,
  `models.py`, `periods.py`, `parsing.py`, `frames.py`): `Operation` and
  `SeriesInfo` moved to `models.py`, `epoch_to_madrid` and `date_range` to
  `periods.py`, `fold`, `is_table_id`, `records_frame`, `tv_params` and the
  `Filters` type to `parsing.py`, and `observations_frame` and `to_tidy` to
  `frames.py`; `client.py` keeps `INEClient`. The CLI entry point `main` in
  `cli.py` is renamed `cli`, and the console script now targets
  `ine_es.cli:cli`; `ine_es.__main__` no longer re-exports it. Public imports
  from `ine_es` are unchanged (`ine_es.main` is still the CLI entry point).
- The publish workflow's version check also covers `__version__` in
  `src/ine_es/__init__.py`.
- Pre-commit hooks are pinned to commit SHAs, with ruff and codespell at the
  versions in `uv.lock`. New hooks check `pyproject.toml`
  (validate-pyproject), that `uv.lock` is current (uv-lock) and the GitHub
  workflows (zizmor, actionlint, check-github-workflows).
- `.gitattributes` keeps line endings LF in the repository and marks the three
  recorded answers that end in a carriage return `-text` (the whitespace and
  end-of-file hooks leave them alone too); `.editorconfig` and a pull-request
  template are added.

### Security

- The workflows' `actions/checkout` steps no longer leave the job's GitHub
  token in the checkout (`persist-credentials: false`); no job pushes. CI's
  token is read-only (`permissions: contents: read`).
  `actions/upload-artifact` in the docs workflow is pinned to the v7.0.2
  commit instead of the `v7` tag.
- Dependabot proposes only releases at least seven days old (`cooldown`);
  security updates are not delayed.

## [0.1.0] - 2026-12-11

### Added

- `INEClient`, a typed client for the Statistics Spain (INE) JSON API
  (Tempus3, `https://servicios.ine.es/wstempus/js`), in Spanish or English
  (`lang="ES"` by default, or `"EN"`, per client or per call).
- Listings: `operations`, `operation`, `tables`, `table_groups`,
  `table_group_values`, `table_series`, `operation_series`, `series_info`,
  `series_values`, `variables`, `variable_values`, `units`, `scales`,
  `periodicities`, `publications` and `publication_dates`, with
  accent- and case-insensitive search; `raw` for any other function.
- Data: `series` (one or many codes), `table` (with server-side `tv`
  filters) and `data` (either, by code). Dates are the period start in the
  Madrid calendar; `start`/`end` take years, quarters, months or days, both
  inclusive; `last_n` asks for the last n periods. Units and scales come
  inline. Confidential cells (`Secreto`) keep their row with `value` NaN and
  `secret` True.
- `tidy=True` (the shared long shape) and `as_polars=True` (optional
  `polars` extra).
- `to_csv`, `to_excel`, `to_parquet`, `to_json` and `write`, all through
  `wrapkit.io.write_frame`; `new_observations` and `update_csv` for
  incremental updates.
- An optional disk cache (off by default; one hour when on), retries on 429/502/503/504 with
  exponential backoff, and a 2 requests per second budget shared by every
  client in the process (INE publishes no limit).
- The `ine-es` command line (python-fire), with `--lang`, `--no-cache`,
  `--log-level` and `--log-file`.

[Unreleased]: https://github.com/hmorao95/ine-es-client/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/hmorao95/ine-es-client/releases/tag/v0.1.0
