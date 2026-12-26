# Usage

## Finding what to download

INE organises its data by statistical *operation* (`IPC` is the CPI). Each
operation publishes *tables*, and each table holds *series*.

```python
from ine_es import INEClient

ine = INEClient(lang="EN")  # "ES" by default

ine.operations(search="consumer price")    # id, code, ioe_code, name, url, ...
op = ine.operation("IPC")                  # Operation(id=25, code='IPC', ...)
ine.tables("IPC", search="ecoicop")        # id, name, periodicity_id, ...
ine.table_groups(50913)                    # the filter axes of a table
ine.table_group_values(50913, 110924)      # their values: variable_id and id
ine.table_series(50902, filters={762: 304092})
ine.series_info("IPC251856")               # SeriesInfo: unit, periodicity, variables
```

Searches are done on the client and ignore accents and case. They match the
names in the language asked for, so search in English with `lang="EN"`.

Other listings: {py:meth}`~ine_es.client.INEClient.operation_series` (one page of up
to 10 000 series per call), {py:meth}`~ine_es.client.INEClient.series_values`,
{py:meth}`~ine_es.client.INEClient.variables`,
{py:meth}`~ine_es.client.INEClient.variable_values`,
{py:meth}`~ine_es.client.INEClient.units`, {py:meth}`~ine_es.client.INEClient.scales`,
{py:meth}`~ine_es.client.INEClient.periodicities`,
{py:meth}`~ine_es.client.INEClient.publications` and
{py:meth}`~ine_es.client.INEClient.publication_dates`.
{py:meth}`~ine_es.client.INEClient.raw` sends any Tempus3 function and returns the
decoded JSON untouched.

## Fetching data

```python
df = ine.series("IPC251856", start="2020", end="2024-06")
df = ine.series(["IPC251856", "IPC251852"], last_n=12)
df = ine.table(50902, filters={762: 304092, 3: [74, 84]}, last_n=3)
df = ine.data("50902", last_n=3)  # digits only: a table; anything else: series
```

The default shape has one row per series and period: `series`,
`series_name`, `date`, `year`, `period_id`, `data_type_id`, `value`,
`secret`, `unit`, `scale` and `scale_factor`. Rows come oldest first within
each series.

### Dates

`date` is the period start in the Madrid calendar (`datetime64[ns]`, no time
zone): a month is its 1st, a quarter its first month, a year 1 January. INE
sends midnight Madrid time as a UTC epoch, which read naively falls on the
previous day; the client converts it in the Europe/Madrid zone.

Weekly data are the exception: INE dates a week on its Thursday, and the client
keeps that date. Week 53 of 2020, which began on 28 December, is 2020-12-31.
Take three days off before joining them with weekly data dated on Mondays.

INE sends no `Fecha` for observations before February 1970; the client dates
them from INE's year and period. An observation without `Fecha` whose period it
cannot date raises `ValueError`.

### Windows

`start` and `end` are periods, both inclusive. A start given as a year,
quarter or month counts from its first day; an end given that way covers the
whole period (`end="2024"` keeps all of 2024, `"2024-Q2"` runs through 30
June). A day is that day. Leave both out for the whole series. `last_n` asks
for the last n periods instead; INE's `nult` overrides a date range silently,
so the client refuses the combination.

### Filters

`filters` (tables only) are INE's `tv` parameters: `{variable_id: value_id}`
(a list of value ids repeats the variable), `"762:304092,3:74"`, or a list of
such texts. Filters on one variable are alternatives; on different variables
they all apply.

### Secret and missing values

A confidential cell (`"Secreto": true`) keeps its row with `value` NaN and
`secret` True; a number sent with the flag is dropped too. A missing value
that is not secret is NaN with `secret` False. The tidy shape has no `secret`
column.

### Units and scales

Values are kept as INE publishes them. `unit` is the unit of measure and
`scale`/`scale_factor` the power of ten (`Thousands`, `1000.0`); for a series
in units the scale is empty and the factor 1.

## Tidy output and polars

`tidy=True` returns the long shape shared by the author's wrappers: `date`,
`series`, `series_name`, `value` and `unit` (with the scale appended, as in
`Persons (Thousands)`), sorted by series and date. `as_polars=True` returns a
polars DataFrame (needs the `polars` extra).

## Files and incremental updates

```python
ine.to_csv("cpi.csv", "IPC251856", start="2020")
ine.to_excel("cpi.xlsx", 50902, filters={762: 304092}, last_n=24, tidy=True)
ine.to_parquet("cpi.parquet", "IPC251856")
ine.to_json("cpi.json", "IPC251856")

new = ine.update_csv("cpi.csv", "IPC251856", tidy=True)
delta = ine.new_observations(old_df, "IPC251856")
```

`update_csv` writes the data on the first run; later runs upsert on
(`series`, `date`), overwrite revised values, append new periods and return
only the new or revised rows (the file is left untouched when nothing
changed). Use the same shape for a given file: the update is wrapkit's
`update_frame`, and a stored file of another shape raises
`wrapkit.incremental.SchemaChangeError` instead of mixing rows. The file is
sorted by `series` and `date` and has the same bytes on every run.

A file that 0.3.0 or earlier wrote for a series that starts before February
1970 has rows with an empty `date` and lacks the other early periods. An update
cannot repair it, so `update_csv` and `new_observations` raise `ValueError`:
delete the file and run `update_csv` again for all the periods it should hold.

## Language

`lang="ES"` (the default) or `"EN"`, on the client or per call. It changes
names and units, not codes or values.

## Requests, cache and errors

The client keeps to 2 requests per second (INE publishes no limit), one
budget for every client in the process; `requests_per_second` may only lower
it. Transient errors (429, 502, 503, 504) are retried with exponential
backoff. Nothing is cached unless you pass `cache_dir` (`cache_ttl`, one hour
by default).

An unknown series (HTTP 500) or table (HTTP 404) raises
`requests.HTTPError`; an empty or non-JSON answer (an unknown operation or
function) raises `ValueError`.

A request INE declines raises `ValueError` with INE's message. A large table
asked for whole, such as `table(30824)`, is declined with "No puede mostrarse
por restricciones de volumen": use `filters`, `start`, `end` or `last_n`.

Some numeric table ids, such as 33387, are not Tempus3 tables: INE gives them no
dates or series codes, only period names. `table` raises `ValueError` for them;
`raw("DATOS_TABLA", 33387)` returns INE's answer as it comes.

## Command line

```bash
ine-es operations --search "price index" --lang EN
ine-es tables IPC --search ecoicop
ine-es table-groups 50913
ine-es series-info IPC251856
ine-es data IPC251856 --start 2020 --end 2024
ine-es data 50902 --filters 762:304092 --last-n 3 --tidy --out cpi.xlsx
ine-es update-csv cpi.csv IPC251856 --tidy
ine-es data IPC251856 --last-n 5 --log-level debug
```

A bare output filename goes under `outputs/`. Errors print one `Error: ...`
line and exit with code 1. An option that does not exist, such as `--filter` for
`--filters`, exits with code 2 before anything is fetched or written.

## Data and terms

INE's content is released under CC BY 4.0
([legal notice](https://www.ine.es/dyngs/AYU/en/index.htm?cid=125)). Cite it
as "Source: INE website: www.ine.es", or "Prepared by the author using data
extracted from the INE website: www.ine.es" when the data have been
processed, with the date of the data's last update.
