Common pitfalls and FAQ
=======================

This page collects Python-specific problems that come up while installing or
using OpenTelemetry Python. Broader guides live in the
`Frequently Asked Questions and Cookbook <https://opentelemetry.io/docs/instrumentation/python/cookbook/>`_.

``pip`` and ``pip3``
----------------------------

Documentation in this repository writes ``pip install ...``. On systems where
the Python 3 installer is only available as ``pip3``, use ``pip3`` for the same
command. This was the case that led to
`pull request #1825 <https://github.com/open-telemetry/opentelemetry-python/pull/1825>`_,
which was closed in favor of a pitfalls page rather than changing every install
example.

The Jaeger exporter is gone
---------------------------

The Jaeger exporters were deprecated and then removed in version 1.22.0
(`pull request #3554 <https://github.com/open-telemetry/opentelemetry-python/pull/3554>`_).
``opentelemetry-exporter-jaeger`` is not part of the current tree. Send traces
with an OTLP exporter instead. Jaeger accepts OTLP directly.

Prometheus exporter and multiprocessing
---------------------------------------

`Issue #3747 <https://github.com/open-telemetry/opentelemetry-python/issues/3747>`_
reports that the Prometheus exporter does not expose every metric when the
application uses ``multiprocessing``. The report points at the Prometheus
Python client's multiprocess mode, which does not support custom collectors.
Until that issue is resolved, do not assume a multiprocess Prometheus scrape
contains metrics recorded in child processes.

Where to set SDK configuration
------------------------------

SDK environment variables are listed in
:doc:`sdk/environment_variables`. API environment variables are listed in
:doc:`api/environment_variables`. Prefer those pages over copying values from
older blog posts, because removed exporters left unused variables behind.

No spans are exported
---------------------

Check these before changing application code:

* A tracer provider must be installed. The default API provider does not export.
* A span processor and an exporter must be attached to that provider.
* The process must shut the provider down, or otherwise flush, before exit if
  spans are exported in batches. A short script can exit before the batch is
  sent.
