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

For typed access with default values and scoped activation, use
:class:`~opentelemetry.context.ContextKey`, :func:`~opentelemetry.context.use_context`,
and :func:`~opentelemetry.context.set_values` (to update multiple keys in a single copy):

.. code-block:: python

   from opentelemetry import context

   INCLUDE_CONTENT = context.ContextKey("include_content", default=False)

   with context.use_context(context.set_value(INCLUDE_CONTENT, True)):
       print(context.get_value(INCLUDE_CONTENT))
       # True

Module contents
---------------

.. automodule:: opentelemetry.context
   :members:
   :undoc-members:
   :show-inheritance:
