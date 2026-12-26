# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.5.0] - 2026-12-26

### Fixed

- A misspelt option, such as `--filter` for `--filters`, stops `ine-es` before
  the command runs. `ine-es update-csv cpi.csv 50902 --filter 762:304092` used to
  fetch the whole table and store it in `cpi.csv`, and only then said that it
  does not know `--filter`; `ine-es data ... --out` wrote its file in the same
  way. The exit code is still 2.

  **Files to fetch again:** a CSV updated by such a call, which holds rows you
  did not ask for. A later update keeps them: delete the file and run
  `update-csv` again with the right option.

### Changed

- Require wrapkit 0.11.10 (`wrapkit>=0.11.10,<0.12`). With it, `start` and `end`
  raise a `ValueError` for a date that does not say its day, month and year for
  certain, instead of guessing:
  - a day and a month that can be exchanged: `01/02/2024` was taken for 2
    January; write `2024-02-01`;
  - a year of two digits, or none: `24-06-15` was taken for 24 June 2015, and
    `Jun-24`, `06/24` and `Jun` for days of the year 1;
  - a month code before the year, such as `M06 2024`, which was taken for 1
    January, or `M062024`; write `2024-M06`;
  - the letter `T`, as in `2024-T2`, which was taken for February; write
    `2024-Q2` or `2024-02`.

  A quarter written `2Q2024` or `24Q2` now counts as a whole quarter in `end`, as
  `2024-Q2` does.

## [0.4.0] - 2026-12-26

### Fixed

- Observations before February 1970 have their date. INE sends them without
  `Fecha`, only with a year and a period, so in every version up to 0.3.0:
  - `series()`, `table()` and the files written from them had rows with an
    empty `date`, placed after the newest ones, and `new_observations()`
    reported them as new on every run;
  - `update_csv()` took all undated rows of a series for one row and kept only
    one: of the 408 months of INE's monthly deaths from 1941 to 1974 (table
    6564) it stored 60;
  - a request for years before 1970 alone failed; 0.3.0 gave the wrong reason,
    that the series is not in INE's Tempus3 database.

  The date now comes from INE's year and period, for months, quarters,
  half-years, years and weeks. Data from February 1970 on are not affected.

  **Files to fetch again:** any file that holds observations before February
  1970. To recognise one, look for rows with an empty `date`. An update cannot
  repair a CSV of `update_csv()`, which lacks the other early periods: delete it
  and run `update_csv()` again for all the periods it should hold. Write other
  files anew with the call that made them.
- With pandas 2.2 or 2.3, `series()` and `table()` no longer stop now and then
  with `FloatingPointError: overflow encountered in multiply` when INE leaves out
  the `Fecha` of some observations. The fault is in pandas, which corrected it in
  3.0; the client now keeps missing dates away from it. It raised an error or
  gave the right dates, so no file needs to be fetched again for it.
- `epoch_to_madrid()` is exact before 1901 with pandas 2 as well: it was 16
  seconds early, so midnight fell on the previous day. INE sends no such epochs,
  so no data were affected.
- The documentation says how weekly data are dated: on the Thursday of the week,
  as INE sends them. It said that `date` is the first day of the period, which
  holds for months, quarters and years. The dates themselves have not changed
  and no file needs to be fetched again.

### Changed

- `update_csv()` and `new_observations()` raise a `ValueError` for a stored file
  or frame that has rows without a date, and leave the file as it is. Updating
  it would store the first periods twice, with and without their date.
- `series()` and `table()` raise a `ValueError` for an observation that INE sends
  without `Fecha` and that is not of a month, quarter, half-year, year or week,
  instead of returning a row without a date. Ask for later years with `start`,
  or use `raw()`.

## [0.3.0] - 2026-12-24

### Fixed

- A request that INE declines now raises a `ValueError` with INE's message, and
  its answer is no longer cached. INE declines large tables asked for whole,
  such as `table(30824)`, with HTTP 200 and "No puede mostrarse por
  restricciones de volumen"; `table()` returned an empty frame, and
  `update_csv()` logged that the file was already up to date. A CSV of a large
  table may therefore be out of date: update it again with `filters`, `start`,
  `end` or `last_n`.
- `table()` raises a `ValueError` that explains the cause for table ids that are
  not in INE's Tempus3 database, such as 33387, whose rows have period names but
  no dates. It used to fail with `KeyError: 'Fecha'`, a traceback on the CLI.

### Changed

- `update_csv` runs on wrapkit's shared update, `update_frame`, instead of
  chaining `select_new`, `upsert` and `write_frame` itself. What it adds,
  keeps and returns is unchanged, and so is an empty fetch creating no file,
  but:
  - the file is sorted by `series` and `date` from the first run on; the
    first run used to keep the fetched order (later runs already sorted it);
  - a stored file of another shape (`tidy` switched on or off) raises
    `wrapkit.incremental.SchemaChangeError` and is left as it is, instead of
    being merged into a file with mixed rows.
- Require wrapkit 0.11 (`wrapkit>=0.11,<0.12`). Nothing changes for users of this package: 0.11 adds a shared update engine (`wrapkit.incremental.update_frame`) that a later release may use.
- Require wrapkit 0.10 (`wrapkit>=0.10,<0.11`). `INEClient` subclasses
  `BaseClient`, so every answer is now recorded with its time and hashes and
  the client can record and replay snapshots. Files it writes through
  `wrapkit.io.write_frame` are now the same bytes on every run and operating
  system (CSV with `\n` line endings).
- The test-fixture notice credits INE with its wording for processed data
  ("Prepared by the author using data extracted from the INE website:
  www.ine.es"), since some fixtures were trimmed, and the README notes that
  INE's site footer shows a CC BY-SA 4.0 badge while its reuse clause, which
  is followed here, says CC BY 4.0.

## [0.2.0] - 2026-12-18

### Changed

- Require wrapkit 0.9 (`wrapkit>=0.9,<0.10`).
- Require wrapkit 0.8 (`wrapkit>=0.8,<0.9`).
- `INEClient` is built on wrapkit's `BaseClient`, which now provides the
  session handling (`close`, `with`), the User-Agent, the timeouts, the
  retries, the throttle and the opt-in disk cache. The constructor and its
  defaults, methods, return values, exceptions and their messages, the rate
  limit and the CLI are unchanged; a caller's session keeps its own
  User-Agent. Small differences:
  - `client.timeout` holds the read timeout (`120.0`) and the new
    `client.connect_timeout` the connect one (`10.0`); `timeout` used to
    hold the `(connect, read)` pair as given, which requests still gets;
  - `client.cache`, `client.retry` and `client.throttle` are read-only
    properties (they were plain attributes); `client.session` can still be
    assigned;
  - `repr(client)` shows the language and timeouts
    (`INEClient(lang='ES', timeout=120.0, connect_timeout=10.0)`), and the
    client gains `user_agent` and `retries` attributes;
  - the User-Agent carries the installed distribution's version
    (`ine-es-client/0.1.0`; it said `0.1`) and is sent with each request
    rather than set on the session's headers, so a caller's session with no
    User-Agent of its own, or only `requests`' default one, now sends the
    client's;
  - a transport error (`requests.ConnectionError`, ...) is re-raised as the
    same type without the original chained to it;
  - cache files hold the whole answer in wrapkit's format under new names,
    so answers cached by 0.1.0 are fetched again once; a cache hit is logged
    after the request's `GET` line;
  - the DEBUG line `HTTP <status> for <path> in <seconds>` is logged once
    per attempt, as before, but no longer repeated once more for the final
    answer.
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
- Every import carries a comment on what the module uses it for, and every
  docstring summary starts with "This module", "This class", "This method" or
  "This function".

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

[Unreleased]: https://github.com/hmorao95/ine-es-client/compare/v0.5.0...HEAD
[0.5.0]: https://github.com/hmorao95/ine-es-client/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/hmorao95/ine-es-client/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/hmorao95/ine-es-client/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/hmorao95/ine-es-client/compare/f1108db24307...v0.2.0
[0.1.0]: https://github.com/hmorao95/ine-es-client/tree/f1108db24307
