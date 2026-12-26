# ine-es-client

A typed Python client for the JSON API of **Statistics Spain (INE, Instituto
Nacional de Estadística)**, the Tempus3 web service behind INEbase
(`https://servicios.ine.es/wstempus/js`).

- Lists operations, their tables, the filters of a table, series, variables
  and the reference lists (units, scales, periodicities, publications), with
  accent- and case-insensitive search.
- Fetches series data (`DATOS_SERIE`) and table data (`DATOS_TABLA`, with
  server-side filters) into [pandas](https://pandas.pydata.org/) DataFrames
  with the unit and scale inline, or into the long shape shared by the
  author's other wrappers (`tidy=True`), or into polars (`as_polars=True`).
- Dates are the period start (for weekly data the Thursday of the week) in the
  Madrid calendar: INE's epochs are Madrid midnight, which read as UTC fall on
  the previous day.
- Keeps confidential cells (`Secreto`) as rows with `value` NaN and
  `secret` True.
- Can cache answers on disk (off by default), retries transient errors, and keeps to a request
  budget shared by every client in the process.
- Writes CSV, Excel, Parquet and JSON, updates CSV files incrementally, and
  has a [python-fire](https://github.com/google/python-fire) command line,
  `ine-es`.

No API key is required; the data is public.

```python
from ine_es import INEClient

ine = INEClient(lang="EN")  # "ES" by default

ine.operations(search="consumer price")
df = ine.series("IPC251856", start="2020")
df = ine.table(50902, filters={762: 304092}, last_n=12, tidy=True)
```

```{toctree}
:maxdepth: 2
:caption: Guide

installation
usage
```

```{toctree}
:maxdepth: 2
:caption: Reference

api
glossary
changelog
```
