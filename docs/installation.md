# Installation

Requires Python 3.12 or newer. The distribution is `ine-es-client`; the
import name is `ine_es`; the command is `ine-es`.

```bash
uv add ine-es-client
# or
pip install ine-es-client
```

`as_polars=True` needs the optional `polars` extra:

```bash
uv add "ine-es-client[polars]"
# or
pip install "ine-es-client[polars]"
```

## No API key

The INE API is public: there is no API key or other secret to configure.

## Cache

There is no cache by default: every call asks INE. Pass `cache_dir` (a folder,
or `wrapkit.cache.DEFAULT_CACHE_DIR` for `~/.cache/ine_es`) and optionally
`cache_ttl` (seconds, one hour by default) to {py:class}`~ine_es.client.INEClient`
to cache answers on disk (`--cache-dir` on the command line).
