# Test fixtures

The JSON files in this folder are real answers of the Statistics Spain (INE)
JSON API, `https://servicios.ine.es/wstempus/js`, recorded on 11 December
2026. They are used only by the offline test suite.

Prepared by the author using data extracted from the INE website:
www.ine.es. This is INE's wording for processed data, used because some files
were trimmed (see "Changes" below). INE releases its content under the
Creative Commons Attribution 4.0 licence (CC BY 4.0); see its legal notice,
<https://www.ine.es/dyngs/AYU/en/index.htm?cid=125>.

Changes: the long listings (`operaciones.json`, `tablas_operacion.json`,
`series_tabla.json`, `series_operacion.json`, `unidades.json`,
`variables.json`, `valores_variable.json`, `publicaciones_operacion.json`,
`publicacion_fechas.json`) were cut to their first three or four items and
re-indented. The other files are as served, including INE's own spellings.
The data were not otherwise altered. Not affiliated with or endorsed by INE.
