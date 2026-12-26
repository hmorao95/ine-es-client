# Glossary

```{glossary}
Tempus3
  INE's dissemination database behind INEbase, served as JSON at
  `https://servicios.ine.es/wstempus/js/{ES|EN}/{FUNCTION}/{input}`.

operation
  A statistical operation (survey or account), such as `IPC`, the Consumer
  Price Index. It has a code (`IPC`), a numeric id (`25`) and an IOE code
  (`30138`, the Inventory of Statistical Operations); any of them addresses it.

table
  A published table of an operation, identified by a numeric id (`50902`).
  Its data come from `DATOS_TABLA`.

series
  One time series, identified by a code such as `IPC251856` (CPI, national,
  overall index, annual rate). Its data come from `DATOS_SERIE`.

variable
  A classification axis (province, ECOICOP group, type of data, ...),
  identified by a numeric id (`115` is provinces). Its values have ids too.

filter
  A `tv=variable_id:value_id` parameter that restricts a table to the series
  with that value. Filters on the same variable are alternatives; on different
  variables they all apply.

group
  A table's filter axis as INE presents it (`GRUPOS_TABLA`); its values
  (`VALORES_GRUPOSTABLA`) give the `variable_id` and `id` to filter on.

Fecha
  INE's observation date: an epoch in milliseconds at midnight, Madrid time,
  of the period start; for weekly data, of the Thursday of the week. The client
  turns it into the `date` column. INE leaves it out of observations before
  February 1970, which the client dates from INE's year and period.

Secreto
  INE's confidentiality flag. A secret cell has no value; the client keeps the
  row with `value` NaN and `secret` True.

data type
  `FK_TipoDato`, the `data_type_id` column: 1 final, 2 provisional.

scale
  The power of ten a series is published in (`Thousands`, factor `1E3`).
  Values are kept as published; `scale` and `scale_factor` say what they are
  worth.

tidy shape
  The long, English-named layout (`date`, `series`, `series_name`, `value`,
  `unit`) shared by the author's API wrappers, returned with `tidy=True`.
```
