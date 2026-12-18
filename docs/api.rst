API reference
=============

Client
------

.. autoclass:: ine_es.client.INEClient
   :members:
   :show-inheritance:
   :exclude-members: distribution, project_url, default_base_url,
      default_timeout, rate_limit, default_rate, throttle_key, retry_policy,
      logger, error_class, key_env, key_params, key_header, key_required,
      missing_key_message, response_encoding, default_cache_ttl,
      force_user_agent, announce_each_attempt, default_connect_timeout

Records
-------

.. autoclass:: ine_es.models.Operation
   :members:

.. autoclass:: ine_es.models.SeriesInfo
   :members:

Helpers
-------

.. autofunction:: ine_es.periods.date_range

.. autofunction:: ine_es.periods.epoch_to_madrid

.. autofunction:: ine_es.parsing.fold

.. autofunction:: ine_es.parsing.is_table_id

Constants
---------

.. data:: ine_es.BASE_URL

   Root of INE's JSON web service,
   ``https://servicios.ine.es/wstempus/js``; the language and the function
   follow.

.. data:: ine_es.DEFAULT_LANG

   Default response language of :class:`ine_es.client.INEClient` (``"ES"``).

.. data:: ine_es.LANGUAGES

   The languages the API speaks: ``("ES", "EN")``.

.. data:: ine_es.RATE_LIMIT

   The request limit the client keeps to, a ``wrapkit.http.RateLimit``: 2
   requests per second. INE publishes no limit for the JSON API; this is the
   client's own polite default, shared by every client in the process.

.. data:: ine_es.parsing.Filters

   The accepted shapes of a ``filters`` argument (INE's ``tv`` parameters):
   ``{variable_id: value_id}`` (a list of value ids repeats the variable), a
   sequence of ``"variable_id:value_id"`` texts, one comma-separated text, or
   ``None``.

.. data:: ine_es.__version__

   The package version.

Command line
------------

.. autofunction:: ine_es.cli.cli

The console script ``ine-es`` runs it; it is also exported as ``ine_es.main``.
