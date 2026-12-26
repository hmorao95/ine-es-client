# Agent guide

Instructions for AI coding agents working in this repository. Human contributors
may find it useful too.

## What this is

`ine-es-client` (import name `ine_es`, command `ine-es`) is a small, typed
Python client for the JSON API of Statistics Spain (INE, Instituto Nacional
de Estadística): the Tempus3 web service,
`https://servicios.ine.es/wstempus/js/{ES|EN}/{FUNCTION}/{input}`
(reference: <https://www.ine.es/dyngs/DAB/en/index.htm?cid=1100>).
It lists operations, tables, series, variables and reference metadata, fetches
series and table data into pandas DataFrames with Madrid-calendar dates,
numeric values, units and confidentiality flags, and has a python-fire CLI. It
mirrors the conventions of
[`ine-pt-client`](https://github.com/hmorao95/ine-pt-client) (Statistics Portugal).

Code identifiers, docstrings, columns and CLI output are in English. INE's
function and field names (`DATOS_SERIE`, `Fecha`, `Secreto`) are kept as INE
spells them, in comments and docstrings that explain them.

Layout:

- `src/ine_es/`: the package, in the standard wrapper layout:
  - `client.py`: the client (`INEClient`) with its request helpers and
    constants; the only module that makes HTTP requests;
  - `models.py`: the `Operation` and `SeriesInfo` dataclasses;
  - `periods.py`: `Fecha` epochs (`epoch_to_madrid`), dates from INE's year
    and period (`period_dates`) and period bounds (`date_range`);
  - `parsing.py`: answer and argument parsing (`records_frame`, `tv_params`,
    the `Filters` type, `fold`, `is_table_id`, ...);
  - `frames.py`: the default and tidy data frames (`observations_frame`,
    `to_tidy`) and the incremental-update readers;
  - `cli.py`: the Fire CLI (`_Cli`, `cli`); the console script targets
    `ine_es.cli:cli`, and `cli` is also exported as `ine_es.main`;
  - `__init__.py` re-exports the public API and defines `__version__`;
    `__main__.py` enables `python -m ine_es`.

  There is no `exceptions.py`: the package raises `ValueError` and the
  `requests` exceptions, and defines no exception classes of its own.
- `tests/`: offline pytest suite fed by real recorded answers in
  `tests/fixtures` (see `NOTICE.md` there), one `test_<module>.py` per
  module, and `test_live.py`, one test marked `live`.
- `examples/`: runnable scripts (not part of the package).
- `docs/`: the Sphinx site (MyST Markdown pages, autodoc API reference). CI
  builds it (`.github/workflows/docs.yml`) and publishes it to GitHub Pages
  from `main`.
- `outputs/`: default destination for CLI extracts (gitignored).

Shared plumbing comes from [`wrapkit`](https://github.com/hmorao95/wrapkit),
from PyPI (`wrapkit>=0.11.10,<0.12`): logging, the HTTP client base class
(`wrapkit.client.BaseClient`: the session, User-Agent, timeouts, retries,
throttling and the disk cache), the tidy shape, polars conversion, incremental updates, file
writing and the CLI runner. Fix shared bugs there, release it, then raise the
bound here. **Write files only through `wrapkit.io.write_frame`**, never
`DataFrame.to_csv` / `to_excel` directly.

## Setup

Managed with [uv](https://docs.astral.sh/uv/). One command:

```bash
uv sync
```

`.python-version` pins the local environment to 3.12, the supported floor. CI
runs the lint and type jobs on 3.12 and the tests on 3.12 and 3.13; each job
sets `UV_PYTHON` to stay on its version.

On Windows, deep checkout paths can exceed the path-length limit: run
`git config core.longpaths true` in the clone, and if `.venv` paths are still
too long, point uv at a short environment folder with
`UV_PROJECT_ENVIRONMENT` (set it for every `uv` command in the session).

Run anything through `uv run`:

```bash
uv run ine-es series-info IPC251856 --lang EN
uv run python -m ine_es --help
```

The INE API is public: there is no API key or other secret.

## Quality gate (must pass before every commit)

CI runs exactly these; run them locally first:

```bash
uv run ruff check .
uv run ruff format --check .
uv run codespell src tests docs README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests         # docstring coverage >= 95%
uv run mypy                                             # strict
uv run ty check
uv run pytest                                           # also checks pyproject == CITATION == README
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html   # docs build, warnings are errors
```

`uv run pytest` also enforces test coverage >= 95% (`fail_under` in
`[tool.coverage.report]`).

`uv run pytest -m live` runs one smoke test against the real API; CI does not.

Do not weaken the gate to make it pass. Fix the code, or if a rule is genuinely
wrong for a case, add a narrowly-scoped ignore with a comment explaining why.
Spanish words that codespell mistakes for English typos (`serie`, `anual`) go
in `[tool.codespell] ignore-words-list`.

`uvx pre-commit run --all-files` runs the hooks in `.pre-commit-config.yaml`
(install them once with `uvx pre-commit install`). Besides ruff, codespell,
mypy and ty they check `pyproject.toml` (validate-pyproject), that `uv.lock`
matches it (uv-lock), and the workflows (zizmor, actionlint,
check-github-workflows). mypy and ty run through `uv run`, at the locked
versions; every other hook is pinned to a commit SHA. Update them with
`uvx pre-commit autoupdate --freeze`, then set ruff and codespell back to the
versions in `uv.lock` if it moved them past those.

## Conventions

- **Docstrings**: Google style: a summary line, an explanatory paragraph when
  useful, then `Args:` / `Returns:` / `Raises:`. `interrogate` and the ruff
  `D`/`DOC` rules enforce this. Comment non-obvious lines.
- **Typing**: `mypy --strict` and `ty` must pass, on `src` and `tests`; annotate
  everything. `from __future__ import annotations` is on.
- **Exceptions**: assign the message to a `msg` variable, then `raise` (ruff
  `EM`). A malformed or empty API response is a `ValueError`; an HTTP error
  status is a `requests.HTTPError` with the request path in the message.
- **HTTP**: `INEClient` subclasses wrapkit's `BaseClient`, which owns the
  session (a caller's session keeps its own User-Agent: `force_user_agent`
  is off), the User-Agent, the timeouts (`timeout` is split into
  `connect_timeout` and `timeout`), the retries, the throttle and the disk
  cache (off by default, the owner's choice: keep it off). Every request
  goes through the single `INEClient._get` choke point, which calls
  `BaseClient._send` with `cache=True`. Retries cover 429/502/503/504
  (`retry_policy`; `_retry_policy` sets the `backoff` argument; exponential
  backoff, `Retry-After` honoured) behind one throttle keyed by host
  (`throttle_key`, `RATE_LIMIT`, 2 req/s; INE publishes no limit), so clients
  share the budget. `requests_per_second` may only slow down. HTTP 500 is not
  retried: INE answers 500 for an unknown series. UTF-8 is forced
  (`response_encoding`). The `_check` hook raises `requests.HTTPError` for
  an error status and `ValueError` for an empty or non-JSON answer, or for
  INE's `{"status": ...}` refusal (HTTP 200), before
  anything is cached; `_cache_key` prefixes wrapkit's key so entries of
  0.1.0 (the decoded JSON) are never read. The public `cache`, `retry` and
  `throttle` are read-only properties over the base class's `_cache` (a
  disabled `DiskCache` when caching is off), `_policy` and `_throttle`.
- **INE quirks** (documented in `client.py`'s module docstring): `DATOS_SERIE`
  needs `date` or `nult`; `nult` overrides `date`; `Fecha` is Madrid midnight
  as a UTC epoch, left out before February 1970 (dated from `Anyo` and
  `FK_Periodo` instead); weekly data are dated on the Thursday, and stored
  files rely on it; `DATOS_TABLA` is newest first; secret cells keep
  their row; a table that is too large is declined with HTTP 200 and
  `{"status": ...}`; TPX tables (`33387`) have no `Fecha` or `COD` and are
  refused.
- **Line length**: formatter targets 88; `E501` allows up to 150.
- **Imports**: fire is imported lazily (inside wrapkit's CLI helpers) on purpose.

## Tests

- Tests never call the INE API. The one exception, `tests/test_live.py`, is
  marked `live` and deselected by default (`-m 'not live'` in `addopts`).
- `tests/conftest.py` has `FakeSession`, which stands in for the
  `requests.Session` and serves the recorded answers by request path
  (`ROUTES`); `overrides` and `queue` inject other answers. The `client`
  fixture is an English client on it, without a disk cache.
- The autouse fixtures clear wrapkit's shared throttle state
  (`wrapkit.testing`'s `wrapkit_fresh_throttles` and `isolated_home`), make
  `time.sleep` a no-op, point the home folder (and so the default cache) at a
  temporary one, and remove the CLI's log handlers.
- CLI tests patch `requests.Session` in `ine_es.client` and call
  `cli([...])`.
- To record a new fixture, save INE's answer as served (trim long listings and
  say so in `tests/fixtures/NOTICE.md`). A file served with carriage returns
  gets a `-text` rule in `.gitattributes` (and a matching `.editorconfig`
  section) so its bytes stay as served.
- Add tests for every new behavior; keep coverage healthy.

## Dependencies

- Add runtime deps with `uv add <pkg>`; dev and typing deps go in the `dev` /
  `typing` groups in `pyproject.toml`. Sphinx, the PyData theme and MyST live
  in the `docs` group (`uv sync --group docs`).

## Citation and data terms

Keep `CITATION.cff` and the README citation in step with each release (the
author e-mail is the GitHub no-reply address), and keep the README "Data and
terms" section true: the MIT License covers the code only; INE's content is
CC BY 4.0 with INE's own citation wording
(<https://www.ine.es/dyngs/AYU/en/index.htm?cid=125>); nothing that INE's
terms forbid redistributing is committed or shipped in the package.

## Writing for human readers

- Code comments, docstrings, docs, changelog entries, commit messages and PR
  descriptions are read later by someone who was not in the session that
  wrote them. Write for that person.
- Describe the final code and what you verified, not what you tried. Start
  with the behaviour a user sees, or the problem being fixed, then the
  implementation. Name functions, files and parameters as they are spelled
  in the code.
- Leave out rejected approaches, intermediate edits, the tools and local
  commands you used, branch or draft status and the history of the session,
  unless the reader needs them to understand the change.
- A PR description says what changed and why. It does not list the checks CI
  runs; it does mention what a reviewer cannot see from CI, such as a run
  against a live API or a decision about a source's data terms.
- Keep existing comments that are still useful; change them only when the
  change makes them wrong.
- Before you finish, reread each text you changed as a reader who has none of
  the session's context.

## Code review

- Review thoroughly: report bugs, regressions, missing or weak tests, unclear
  code, needless complexity and anything that departs from this guide.
- Number the findings and order them from most to least severe. Give the file
  and line for each, and say whether it blocks the merge.
- Review the change itself: leave pre-existing problems in code it does not
  touch out of the review, and do not hold human authors to rules meant only
  for agents (committing as the repo owner, for example).

## Git and releases

- Work on a branch (`feature/…`, `fix/…`, `chore/…`), open a PR, and squash-merge
  once CI is green. Reference issues with `Closes #N`.
- **Commit as the repo owner.** Do not skip hooks or bypass signing.
- **Releasing** (SemVer): after merging to `main`,
  1. move the `[Unreleased]` changelog items under a new `## [X.Y.Z] - <date>`
     section and update the compare links at the bottom;
  2. bump the version in **`pyproject.toml`**, **`CITATION.cff`**, the README
     citation line, `src/ine_es/__init__.py` (`__version__`) and **`uv.lock`**
     (`uv lock`);
  3. commit, push, wait for CI;
  4. `git tag -a vX.Y.Z` and `gh release create vX.Y.Z`.
- Releases publish to PyPI as `ine-es-client`: publishing a GitHub release
  runs `.github/workflows/publish.yml` (release only, no manual trigger),
  which checks that the tag, `pyproject`, `CITATION` and `__version__` agree, then
  runs `uv build` and `uv publish` through PyPI Trusted Publishing (needs the
  Trusted Publisher and the `pypi` environment).
