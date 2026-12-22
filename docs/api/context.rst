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

   with INCLUDE_CONTENT.use(True):
       print(INCLUDE_CONTENT.get())
       # True

``ContextKey`` vs. :class:`contextvars.ContextVar`
--------------------------------------------------

:class:`~opentelemetry.context.ContextKey` keeps state inside OpenTelemetry's
immutable ``Context`` so it propagates automatically with
:func:`~opentelemetry.context.get_current`, explicit ``context=...`` APIs
(such as ``start_span`` and ``SpanProcessor.on_start``), and
``contextvars.copy_context()``.

Because OpenTelemetry's ``Context`` is a single immutable snapshot restored as
a whole when a scoped block exits (whereas each :class:`contextvars.ContextVar`
is an independent mutable slot):

* Use :class:`~opentelemetry.context.ContextKey` for lexically scoped telemetry
  or cross-cutting state that should travel with OTel ``Context`` snapshots.
* Use :class:`contextvars.ContextVar` for non-telemetry application or
  framework state, or when code inside a nested ``with`` block (such as
  ``start_as_current_span``) needs to imperatively set a value that must
  outlive that block (since exiting an OTel ``with`` block rolls back the
  entire ``Context`` snapshot).

Module contents
---------------

.. automodule:: opentelemetry.context
   :members:
   :undoc-members:
   :show-inheritance:
