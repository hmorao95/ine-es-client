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

Answers are cached on disk in `~/.cache/ine_es` for one hour by default.
Pass `cache_dir` and `cache_ttl` (seconds) to {py:class}`~ine_es.INEClient`
to change that, or `cache_dir=None` to turn it off (`--no-cache` on the
command line).
