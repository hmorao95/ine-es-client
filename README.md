# ine-es-client
*This project is independent and not affiliated with or endorsed by the National Statistics Institute of Spain (INE).*
*It was built to make research data extraction from the National Statistics Institute of Spain (INE) less burdensome and more reproducible: every request is rate-limited, logged and recorded with its provenance.*

[![Tests](https://github.com/hmorao95/ine-es-client/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/ine-es-client/actions/workflows/ci.yml)
[![Docs](https://github.com/hmorao95/ine-es-client/actions/workflows/docs.yml/badge.svg)](https://github.com/hmorao95/ine-es-client/actions/workflows/docs.yml)
[![PyPI](https://img.shields.io/pypi/v/ine-es-client.svg)](https://pypi.org/project/ine-es-client/)
[![Downloads](https://static.pepy.tech/badge/ine-es-client/month)](https://pepy.tech/projects/ine-es-client)
[![GitHub release](https://img.shields.io/github/v/release/hmorao95/ine-es-client)](https://github.com/hmorao95/ine-es-client/releases)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2.svg)](https://mypy-lang.org/)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)
[![zizmor](https://img.shields.io/badge/%F0%9F%8C%88-zizmor-white?labelColor=white)](https://zizmor.sh/)
![Keep a Changelog](https://img.shields.io/badge/changelog-Keep%20a%20Changelog-orange.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)

A typed Python client for the JSON API of **Statistics Spain (INE, Instituto
Nacional de Estadística)**, the Tempus3 web service behind INEbase.

INE serves every published series through one JSON service,
`https://servicios.ine.es/wstempus/js/{ES|EN}/{FUNCTION}/{input}`
([reference](https://www.ine.es/dyngs/DAB/en/index.htm?cid=1100)). It works,
but has quirks that make it awkward to use directly. This client hides them:

- Lists **operations** (statistical surveys such as `IPC`, the CPI), their
  **tables**, the groups and values that filter a table, the **series** of a
  table or an operation, **variables** and their values, and the reference
  lists (units, scales, periodicities, publications and release dates).
  Listings can be searched client-side, ignoring accents and case.
- Fetches **series data** (`DATOS_SERIE`, one or many codes) and **table
  data** (`DATOS_TABLA`, with server-side `tv` filters) into pandas
  DataFrames, with the unit and scale inline.
- Dates are right: INE's `Fecha` is an epoch at midnight **Madrid time** of
  the period start, which read as UTC lands on the previous day. The client
  converts it in the Europe/Madrid zone, so October 2025 is `2025-10-01` and
  the second quarter is `YYYY-04-01`. INE sends no `Fecha` for observations
  before February 1970; the client dates them from INE's year and period.
  Weekly data carry the Thursday of the week, the date INE gives them.
- `DATOS_SERIE` answers 404 without a date range, so the client always sends
  one (`date=:` is the whole series). `start`/`end` take years, quarters,
  months or days; `last_n` asks for the last n periods (INE's `nult`, which
  silently overrides a date range, so combining the two is refused).
- Keeps INE's confidential cells (`Secreto`) as rows with `value` NaN and
  `secret` True (see [Secret and missing values](#secret-and-missing-values)).
- Rows come oldest first per series (`DATOS_TABLA` sends them newest first).
- Speaks English or Spanish (`lang="EN"` or `"ES"`, per client or per call).
- Can cache answers on disk (off by default), retries
  transient errors (429, 502, 503, 504) with exponential backoff, and keeps to
  a request budget shared by every client in the process (see
  [Request limits](#request-limits)).
- Writes CSV, Excel, Parquet and JSON, keeps a CSV up to date incrementally,
  and returns polars frames on request.

No API key required; the data is public. Code identifiers, docstrings, columns
and CLI output are in English; INE's function names (`DATOS_SERIE`, ...) are
kept as INE spells them.

## Installation

```bash
uv add ine-es-client
# or
pip install ine-es-client
```

The distribution is `ine-es-client`; the import name is `ine_es`; the command
is `ine-es`. Requires Python 3.12 or newer. No API key or other secret is
needed.

## Usage

```python
from ine_es import INEClient

ine = INEClient(lang="EN")  # lang="ES" by default

# Find what to download
ine.operations(search="consumer price")  # id, code, ioe_code, name, url, ...
ine.operation("IPC")  # Operation(id=25, code='IPC', ...)
ine.tables("IPC", search="ecoicop")  # tables of an operation
ine.table_groups(50913)  # the filters of a table ...
ine.table_group_values(50913, 110924)  # ... and their values (variable_id, id)
ine.table_series(50902, filters={762: 304092})  # series of a table, filtered
ine.series_info("IPC251856")  # SeriesInfo: unit, periodicity, variables

# Data
df = ine.series("IPC251856", start="2020", end="2024-06")
df = ine.series(["IPC251856", "IPC251852"], last_n=12)
df = ine.table(50902, filters={762: 304092, 3: [74, 84]}, last_n=3, tidy=True)
df = ine.data("50902", last_n=3)  # digits only: a table; anything else: series
```

`series` and `table` return one row per series and period:

| Column | Content |
|---|---|
| `series`, `series_name` | Series code (`IPC251856`) and name |
| `date` | First day of the period, for weekly data the Thursday of the week; `datetime64[ns]` (Madrid calendar date) |
| `year`, `period_id` | INE's year and period id (1-12 months, 19-22 quarters, 26-27 half-years, 28 year, 29-81 weeks 1-53) |
| `data_type_id` | INE's data type (`FK_TipoDato`): 1 final, 2 provisional |
| `value` | `float64`, as published (`NaN` when missing or secret) |
| `secret` | `True` for a confidential cell |
| `unit` | Unit of measure (`Rates`, `Index`, `Euros`, ...) |
| `scale`, `scale_factor` | Scale name (`Thousands`) and factor (`1000.0`); empty / 1 for units |

Values are never multiplied by the scale: a series in thousands of persons
keeps INE's numbers, and `scale_factor` says what they are worth.

`start` and `end` are periods, both inclusive. A start given as a year,
quarter or month counts from its first day (`"2020"`, `"2020-Q2"`, `"2020-06"`
or `"202006"`); an end given that way covers the whole period (`end="2024"`
keeps all of 2024). A day (`"2024-06-15"`, or a `date`) is that day. Leave
both out for the whole series.

`filters` (tables only) are INE's `tv` parameters: `{variable_id: value_id}`
(a list of value ids repeats the variable), `"762:304092,3:74"`, or a list of
such texts. Filters on the same variable are alternatives; filters on
different variables all apply. `table_groups` and `table_group_values` list
what a table accepts.

Other listings: `operation_series` (one page of up to 10 000 series per call),
`series_values`, `variables`, `variable_values`, `units`, `scales`,
`periodicities`, `publications` and `publication_dates`. `raw(function, item,
**params)` sends any Tempus3 function and returns the decoded JSON untouched.

### Tidy output

`tidy=True` gives the long shape shared by the author's API wrappers, so INE
series stack with other sources:

| Column | Content |
|---|---|
| `date` | First day of the period, for weekly data the Thursday of the week; `datetime64[ns]` |
| `series`, `series_name` | Series code and name |
| `value` | `float64` (`NaN` when missing or secret) |
| `unit` | Unit, with the scale when there is one: `Persons (Thousands)` |

Rows are sorted by series, then date.

### Secret and missing values

INE marks a confidential cell with `"Secreto": true` and no value. Such a
cell keeps its row: `value` is NaN and `secret` is True, so a gap is visible
and not confused with a period that was never published. Should INE send a
number with the flag, it is dropped too. A missing value that is not secret
(INE sends `"Valor": null`) is also NaN, with `secret` False. The tidy shape
has no `secret` column; there both kinds of gap are NaN. Filter on
`df["secret"]` in the default shape to tell them apart.

### Language

`lang` is `"ES"` (the default) or `"EN"`, on the client or per call
(`ine.series(..., lang="EN")`). It changes names and units (`Tasas` and
`Rates`), not codes or values. Spanish is the default because INE's own
labels are complete; some English translations are partial.

### Polars

`as_polars=True` returns a `polars.DataFrame` from `series`, `table` and
`data` (also with `tidy=True`). polars is an optional extra:

```bash
uv add "ine-es-client[polars]"
# or
pip install "ine-es-client[polars]"
```

### Files and incremental updates

```python
ine.to_csv("cpi.csv", "IPC251856", start="2020")
ine.to_excel("cpi.xlsx", 50902, filters={762: 304092}, last_n=24, tidy=True)
ine.to_parquet("cpi.parquet", "IPC251856")
ine.to_json("cpi.json", "IPC251856")
ine.write("cpi.parquet", "IPC251856")  # format from the extension
```

All files go through `wrapkit.io.write_frame`. `update_csv` keeps a CSV
current: the first run writes the data; later runs fetch again, upsert on
(`series`, `date`), overwrite revised values (INE revises provisional data),
append new periods and keep older history. It returns only the new or revised
rows (empty, with the file untouched, when nothing changed).
`new_observations` is the file-free version: it takes a DataFrame or a CSV
path and returns what is missing from it.

```python
new = ine.update_csv("cpi.csv", "IPC251856", tidy=True)
delta = ine.new_observations(old_df, "IPC251856", include_revisions=True)
```

Use the same shape (`tidy` or not) for a given file: the update is wrapkit's
`update_frame`, and a stored file of another shape raises
`wrapkit.incremental.SchemaChangeError` instead of mixing rows. The file is
sorted by `series` and `date` and has the same bytes on every run.

Version 0.3.0 and earlier gave observations before February 1970 no date, and
`update_csv` kept only one of them per series. Such a file has rows with an
empty `date`. An update cannot repair it, so `update_csv` and
`new_observations` raise `ValueError`: delete the file and run `update_csv`
again for all the periods it should hold.

## Command line

The `ine-es` command is generated with
[python-fire](https://github.com/google/python-fire); each subcommand mirrors a
client method:

```bash
uv run ine-es operations --search "price index" --lang EN
uv run ine-es operation IPC
uv run ine-es tables IPC --search ecoicop
uv run ine-es table-groups 50913
uv run ine-es table-group-values 50913 110924
uv run ine-es table-series 50902 --filters 762:304092
uv run ine-es series-info IPC251856 --lang EN
uv run ine-es data IPC251856 --start 2020 --end 2024
uv run ine-es data IPC251856,IPC251852 --last-n 12 --tidy
uv run ine-es data 50902 --filters 762:304092 --last-n 3 --out cpi.xlsx   # .csv, .xlsx, .parquet, .json
uv run ine-es update-csv cpi.csv IPC251856 --tidy
uv run ine-es units
uv run ine-es --help
```

A bare output filename is written under `outputs/`. `python -m ine_es ...`
works too. Codes are passed on exactly as typed (a value id such as `00` keeps
its zeros). `--lang EN|ES`, `--cache-dir`, `--no-cache`, `--log-level` and `--log-file` work
with any subcommand.

## Request limits

INE publishes no request limit for the JSON API (its reference page,
<https://www.ine.es/dyngs/DAB/en/index.htm?cid=1100>, read 11 December 2026,
states none). This client keeps to a polite **2 requests per second**
(`RATE_LIMIT`), one budget shared by every `INEClient` in the process, retries
included. To slow down:

```python
ine = INEClient(requests_per_second=0.5)  # one request every 2 s
```

A rate above 2 per second raises `wrapkit.http.RateLimitError`. Retries cover
429, 502, 503 and 504 with exponential backoff (`backoff` is the first wait,
doubled per retry; a numeric `Retry-After` is honoured). HTTP 500 is not
retried: INE answers 500 for an unknown series code, and retrying only delays
the error. The limit is enforced per process: separate processes do not
coordinate.

There is no cache by default: every call asks INE, so you always get its
current data. To spare repeated requests, pass `cache_dir` (a folder, or
`wrapkit.cache.DEFAULT_CACHE_DIR` for `~/.cache/ine_es`; `--cache-dir` on the
CLI) and optionally `cache_ttl` (seconds, one hour by default). Errors are
never cached.

## Errors

- An unknown series (HTTP 500) or table (HTTP 404) raises
  `requests.HTTPError`, with the request path in the message.
- An unknown operation (INE answers an empty 200), an unknown function
  (a plain-text 200) or any other answer that is not JSON raises
  `ValueError`, as do bad arguments (`last_n` with `start`, a bad filter).
- A request INE declines raises `ValueError` with INE's message. A large table
  asked for whole, such as `table(30824)`, is declined with "No puede mostrarse
  por restricciones de volumen": use `filters`, `start`, `end` or `last_n`.
- Some numeric table ids, such as 33387, are not Tempus3 tables: INE gives them
  no dates or series codes, only period names. `table` raises `ValueError` for
  them; `raw("DATOS_TABLA", 33387)` returns INE's answer as it comes.
- An observation without `Fecha` raises `ValueError` when its period is not a
  month, quarter, half-year, year or week, because this client cannot date it.
  One such row stops the whole call; `start="1970-02"` leaves it out.

On the CLI, these print one `Error: ...` line and exit with code 1.

## Logging

The library logs to the `ine_es` logger and stays silent until you attach a
handler. Each request (path, parameters, status and time) and each cache hit
goes out at `DEBUG`; one summary line per fetch goes out at `INFO`. The API is
public, so there is no key to hide.

```python
import logging

logging.basicConfig(format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("ine_es").setLevel(logging.INFO)
```

On the command line:

```bash
uv run ine-es data IPC251856 --last-n 5 --log-level debug   # log lines on stderr
uv run ine-es data IPC251856 --out cpi.csv --log-file ine-es.log   # plus a DEBUG file
```

`--log-level` takes `debug`, `info` (the default), `warning` (quiet) or `error`. When a
command fails, the short error is printed and the full traceback goes to the
log.

## Documentation

A [Sphinx](https://www.sphinx-doc.org/) site (installation, usage, glossary,
API reference and changelog) lives in `docs/`. Build it locally with
`uv run --group docs sphinx-build docs docs/_build/html`, then open
`docs/_build/html/index.html`. CI builds it on every push and pull request
(warnings are errors) and publishes it to
<https://hmorao95.github.io/ine-es-client/> from `main`.

## Development

See AGENTS.md for the quality gate (ruff, codespell, deptry, interrogate,
strict mypy, ty, pytest and the docs build), which CI runs on every push. The
tests serve small real INE answers recorded in `tests/fixtures` through a fake
HTTP session, so they never call the API. One optional test, marked `live`,
runs against the real API and is excluded by default:

```bash
uv run pytest -m live
```

## Citation

If you use this package, please cite it (see CITATION.cff):

> Morão, H. (2026). *ine-es-client* (version 0.4.0). https://github.com/hmorao95/ine-es-client

## Data and terms

The MIT License covers this code only, not the data. The statistics are
published by Statistics Spain (INE). INE's legal notice
(<https://www.ine.es/dyngs/AYU/en/index.htm?cid=125>, read 11 December 2026)
releases its content under CC BY 4.0 and asks for the source to be cited as
"Source: INE website: www.ine.es", or, when the data have been processed,
"Prepared by the author using data extracted from the INE website:
www.ine.es", together with the date of the data's last update. Do not suggest
that INE endorses your use. INE's site footer shows a CC BY-SA 4.0 badge, but
the legal notice's reuse clause, which is the specific term and is followed
here, says CC BY 4.0. This repository ships no data apart from small test
fixtures recorded from the API, trimmed and so credited with the processed-data
wording (see `tests/fixtures/NOTICE.md`). Not affiliated with or endorsed by
INE.
