opentelemetry.context package
=============================

OpenTelemetry context values are immutable snapshots. Functions such as
``set_value`` return a new ``Context`` object rather than mutating the
current one.

There are two common ways to use a context:

* Pass it explicitly to APIs that accept a ``context=...`` parameter.
* Attach it with ``context.attach`` so it becomes current for the
  current execution unit, then restore the previous context with
  ``context.detach``.

For example:

.. code-block:: python

   from opentelemetry import context

   ctx = context.set_value("key", "value")

   print(context.get_current().get("key"))
   # None

   token = context.attach(ctx)
   try:
       print(context.get_current().get("key"))
       # value
   finally:
       context.detach(token)

   # Or equivalently using the context manager helper:
   with context.use_context(ctx):
       print(context.get_current().get("key"))
       # value

For generators, async generators, coroutines, and thread-pool / callback handoffs,
use :func:`~opentelemetry.context.wrap_generator`,
:func:`~opentelemetry.context.wrap_async_generator`,
:func:`~opentelemetry.context.wrap_coroutine`, or
:func:`~opentelemetry.context.bind_callable`.

Module contents
---------------

.. automodule:: opentelemetry.context
   :members:
   :undoc-members:
   :show-inheritance:
