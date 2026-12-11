API reference
=============

Client
------

.. autoclass:: ine_es.INEClient
   :members:
   :show-inheritance:

Records
-------

.. autoclass:: ine_es.Operation
   :members:

.. autoclass:: ine_es.SeriesInfo
   :members:

Helpers
-------

.. autofunction:: ine_es.date_range

.. autofunction:: ine_es.epoch_to_madrid

.. autofunction:: ine_es.fold

.. autofunction:: ine_es.is_table_id

Constants
---------

.. data:: ine_es.BASE_URL

   Root of INE's JSON web service,
   ``https://servicios.ine.es/wstempus/js``; the language and the function
   follow.

.. data:: ine_es.DEFAULT_LANG

   Default response language of :class:`ine_es.INEClient` (``"ES"``).

.. data:: ine_es.LANGUAGES

   The languages the API speaks: ``("ES", "EN")``.

.. data:: ine_es.RATE_LIMIT

   The request limit the client keeps to, a ``wrapkit.http.RateLimit``: 2
   requests per second. INE publishes no limit for the JSON API; this is the
   client's own polite default, shared by every client in the process.

.. data:: ine_es.client.Filters

   The accepted shapes of a ``filters`` argument (INE's ``tv`` parameters):
   ``{variable_id: value_id}`` (a list of value ids repeats the variable), a
   sequence of ``"variable_id:value_id"`` texts, one comma-separated text, or
   ``None``.

.. data:: ine_es.__version__

   The package version.

Command line
------------

.. autofunction:: ine_es.main
