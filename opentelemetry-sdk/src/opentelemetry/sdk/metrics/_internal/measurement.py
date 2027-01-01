# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from logging import getLogger
from typing import TYPE_CHECKING

from opentelemetry.attributes import _SCALAR_TYPES, _clean_attribute_value
from opentelemetry.context import Context
from opentelemetry.util.types import Attributes

_logger = getLogger(__name__)

if TYPE_CHECKING:
    from opentelemetry.sdk.metrics._internal._view_instrument_match import _HashedAttributes
    from opentelemetry.sdk.metrics._internal.instrument import _Instrument


@dataclass(slots=True)
class Measurement:
    """
    Represents a data point reported via the metrics API to the SDK.

    A ``Measurement`` is created by the SDK for every synchronous instrument
    call and for every ``Observation`` yielded by an asynchronous callback, so
    it is deliberately lightweight: it is a ``__slots__`` dataclass that avoids
    the per-field ``object.__setattr__`` cost of a frozen dataclass, and it
    does not copy ``attributes`` when they are already valid. Treat instances
    as read-only; the only mutation the SDK performs after construction is
    caching derived data in private fields.

    Attributes:
        value: Measured value
        time_unix_nano: The time the API call was made to record the Measurement
        instrument: The instrument that produced this `Measurement`.
        context: The active Context of the Measurement at API call time.
        attributes: Measurement attributes. When the caller passes a plain
            ``dict`` of valid keys and scalar values it is referenced rather
            than copied; the SDK takes its own copy wherever it retains the
            attributes (metric streams and exemplars), so mutating the dict
            after the API call returns is safe.
            Mutating it from another thread while the call is in progress is
            not supported: the SDK may read the dict several times during the
            call, so the results can be inconsistent. Mutating mutable
            attribute values (lists or dicts) outside of the Measurement
            object can lead to undefined and bad behavior.
    """

    value: int | float
    time_unix_nano: int
    instrument: _Instrument
    context: Context
    attributes: Attributes = None
    # Slot reserved for ``_ViewInstrumentMatch`` to cache
    # ``_hash_attributes(attributes)`` across readers and views; it has to be
    # declared here because the class uses ``__slots__``.
    _hashed_attributes: _HashedAttributes | None = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        attrs = self.attributes
        if attrs is None:
            return
        if type(attrs) is dict:  # pylint: disable=unidiomatic-typecheck
            # Fast path: a plain dict whose keys are non-empty ``str`` and
            # whose values ``_clean_attribute_value`` returns unchanged
            # (``_SCALAR_TYPES``) is already clean, so it is used as-is.
            # ``_clean_attribute_value`` would iterate it anyway, so scanning
            # first only costs a partial extra pass when the dict is not clean.
            for key, val in attrs.items():
                if not key or not isinstance(key, str) or not isinstance(val, _SCALAR_TYPES):
                    break
            else:
                return
            self.attributes = _clean_attribute_value(attrs, None)
        elif isinstance(attrs, Mapping):
            self.attributes = _clean_attribute_value(attrs, None)
        else:
            _logger.warning(
                "Invalid type '%s' for attributes. Expected a Mapping or None.",
                type(attrs),
            )
            self.attributes = None
