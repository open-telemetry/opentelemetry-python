# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=too-many-ancestors, unused-import

from __future__ import annotations

import math
from collections.abc import Callable, Generator, Iterable, Sequence
from logging import getLogger
from time import time_ns
from typing import (
    TYPE_CHECKING,
    Protocol,
    cast,
    runtime_checkable,
)

# This kind of import is needed to avoid Sphinx errors.
from opentelemetry.context import Context, get_current
from opentelemetry.metrics import (
    Asynchronous,
    CallbackT,
    Observation,
    Synchronous,
)
from opentelemetry.metrics import Counter as APICounter
from opentelemetry.metrics import Histogram as APIHistogram
from opentelemetry.metrics import ObservableCounter as APIObservableCounter
from opentelemetry.metrics import ObservableGauge as APIObservableGauge
from opentelemetry.metrics import (
    ObservableUpDownCounter as APIObservableUpDownCounter,
)
from opentelemetry.metrics import UpDownCounter as APIUpDownCounter
from opentelemetry.metrics import _Gauge as APIGauge
from opentelemetry.metrics._internal.instrument import (
    CallbackOptions,
    _InstrumentAdvisory,
)
from opentelemetry.sdk.metrics._internal.measurement import Measurement
from opentelemetry.util.types import Attributes

if TYPE_CHECKING:
    from opentelemetry.sdk.metrics._internal import (
        _ProxyMeterConfig,
    )
    from opentelemetry.sdk.metrics._internal.measurement_consumer import (
        MeasurementConsumer,
    )
    from opentelemetry.sdk.util.instrumentation import InstrumentationScope


_logger = getLogger(__name__)


_NAME_ERROR_MESSAGE = "Expected ASCII string of maximum length 255 characters but got {}"
_UNIT_ERROR_MESSAGE = "Expected ASCII string of maximum length 63 characters but got {}"

_Callback = Callable[[CallbackOptions], Iterable[Observation]]


@runtime_checkable
class _Instrument(Protocol):
    name: str
    unit: str
    description: str
    instrumentation_scope: InstrumentationScope
    _creation_time_unix_nano: int


class _Synchronous(_Instrument, Synchronous):
    def __init__(
        self,
        name: str,
        instrumentation_scope: InstrumentationScope,
        measurement_consumer: MeasurementConsumer,
        unit: str = "",
        description: str = "",
        *,
        _advisory: _InstrumentAdvisory | None = None,
        _meter_config: _ProxyMeterConfig | None = None,
    ):
        # pylint: disable=no-member
        result = self._check_name_unit_description(name, unit, description)

        if result["name"] is None:
            # pylint: disable=broad-exception-raised
            raise Exception(_NAME_ERROR_MESSAGE.format(name))

        if result["unit"] is None:
            # pylint: disable=broad-exception-raised
            raise Exception(_UNIT_ERROR_MESSAGE.format(unit))

        name = result["name"]
        unit = result["unit"]
        description = cast(str, result["description"])

        self.name = name.lower()
        self.unit = unit
        self.description = description
        self._creation_time_unix_nano = time_ns()
        self.instrumentation_scope = instrumentation_scope
        self._measurement_consumer = measurement_consumer
        self._advisory = _advisory or _InstrumentAdvisory()
        self._meter_config = _meter_config
        super().__init__(name, unit=unit, description=description)

    def _is_enabled(self) -> bool:
        return self._meter_config is None or self._meter_config.is_enabled


class _Asynchronous(_Instrument, Asynchronous):
    def __init__(
        self,
        name: str,
        instrumentation_scope: InstrumentationScope,
        measurement_consumer: MeasurementConsumer,
        callbacks: Sequence[CallbackT] | None = None,
        unit: str = "",
        description: str = "",
        *,
        _advisory: _InstrumentAdvisory | None = None,
        _meter_config: _ProxyMeterConfig | None = None,
    ):
        # pylint: disable=no-member
        result = self._check_name_unit_description(name, unit, description)

        if result["name"] is None:
            # pylint: disable=broad-exception-raised
            raise Exception(_NAME_ERROR_MESSAGE.format(name))

        if result["unit"] is None:
            # pylint: disable=broad-exception-raised
            raise Exception(_UNIT_ERROR_MESSAGE.format(unit))

        name = result["name"]
        unit = result["unit"]
        description = cast(str, result["description"])

        self.name = name.lower()
        self.unit = unit
        self.description = description
        self._creation_time_unix_nano = time_ns()
        self.instrumentation_scope = instrumentation_scope
        self._measurement_consumer = measurement_consumer
        self._advisory = _advisory or _InstrumentAdvisory()
        self._meter_config = _meter_config
        super().__init__(name, callbacks, unit=unit, description=description)

        self._callbacks: list[_Callback] = []

        if callbacks is not None:
            for callback in callbacks:
                if isinstance(callback, Generator):
                    # advance generator to it's first yield
                    next(callback)

                    def inner(
                        options: CallbackOptions,
                        callback: Generator[Iterable[Observation], CallbackOptions, None] = callback,
                    ) -> Iterable[Observation]:
                        """Resume the generator callback and return what it yields next.

                        ``callback`` is bound as a default argument so that each iteration of
                        the enclosing loop captures its own generator rather than the last one.

                        Args:
                            options: The collection options to send into the generator.
                            callback: The generator to resume. Bound at definition time, a
                                caller never passes it.

                        Returns:
                            The observations the generator yields, or an empty list once the
                            generator is exhausted.
                        """
                        try:
                            return callback.send(options)
                        except StopIteration:
                            return []

                    self._callbacks.append(inner)
                else:
                    self._callbacks.append(callback)

    def _is_enabled(self) -> bool:
        return self._meter_config is None or self._meter_config.is_enabled

    def callback(self, callback_options: CallbackOptions) -> Iterable[Measurement]:
        if not self._is_enabled():
            return
        for callback in self._callbacks:
            try:
                for api_measurement in callback(callback_options):
                    if not math.isfinite(api_measurement.value):
                        _logger.warning(
                            "Callback returned a non-finite value %s for instrument %s, ignoring measurement.",
                            api_measurement.value,
                            self.name,
                        )
                        continue
                    yield Measurement(
                        api_measurement.value,
                        time_unix_nano=time_ns(),
                        instrument=self,
                        context=(api_measurement.context if api_measurement.context is not None else get_current()),
                        attributes=api_measurement.attributes,
                    )
            except Exception:  # pylint: disable=broad-exception-caught
                _logger.exception("Callback failed for instrument %s.", self.name)


class Counter(_Synchronous, APICounter):
    """Synchronous instrument for a quantity that only ever increases."""

    def __new__(cls, *args, **kwargs):
        if cls is Counter:
            raise TypeError("Counter must be instantiated via a meter.")
        return super().__new__(cls)

    def add(
        self,
        amount: float,
        attributes: Attributes = None,
        context: Context | None = None,
    ):
        """Add a non-negative increment to the counter.

        Args:
            amount: How much to add. It has to be finite and non-negative.
            attributes: Attributes to attach to the measurement, which decide
                which time series within the metric stream it lands in.
                ``None`` means no attributes.
            context: The context to associate with the measurement, which is
                what a trace-based exemplar filter inspects. ``None`` means
                the context current at the moment of the call.
        """
        if not self._is_enabled():
            super().add(amount, attributes=attributes, context=context)
            return

        if not math.isfinite(amount):
            _logger.warning(
                "Add amount %s is not finite on Counter %s, ignoring measurement.",
                amount,
                self.name,
            )
            return
        if amount < 0:
            _logger.warning("Add amount must be non-negative on Counter %s.", self.name)
            return
        time_unix_nano = time_ns()
        self._measurement_consumer.consume_measurement(
            Measurement(
                amount,
                time_unix_nano,
                self,
                context if context is not None else get_current(),
                attributes,
            )
        )


class UpDownCounter(_Synchronous, APIUpDownCounter):
    """Synchronous instrument for a quantity that rises and falls."""

    def __new__(cls, *args, **kwargs):
        if cls is UpDownCounter:
            raise TypeError("UpDownCounter must be instantiated via a meter.")
        return super().__new__(cls)

    def add(
        self,
        amount: float,
        attributes: Attributes = None,
        context: Context | None = None,
    ):
        """Add a signed delta to the counter.

        Args:
            amount: How much to add. It may be negative, and has to be
                finite.
            attributes: Attributes to attach to the measurement, which decide
                which time series within the metric stream it lands in.
                ``None`` means no attributes.
            context: The context to associate with the measurement, which is
                what a trace-based exemplar filter inspects. ``None`` means
                the context current at the moment of the call.
        """
        if not self._is_enabled():
            super().add(amount, attributes=attributes, context=context)
            return

        if not math.isfinite(amount):
            _logger.warning(
                "Add amount %s is not finite on UpDownCounter %s, ignoring measurement.",
                amount,
                self.name,
            )
            return
        time_unix_nano = time_ns()
        self._measurement_consumer.consume_measurement(
            Measurement(
                amount,
                time_unix_nano,
                self,
                context if context is not None else get_current(),
                attributes,
            )
        )


class ObservableCounter(_Asynchronous, APIObservableCounter):
    """Asynchronous instrument whose callbacks report a running total."""

    def __new__(cls, *args, **kwargs):
        if cls is ObservableCounter:
            raise TypeError("ObservableCounter must be instantiated via a meter.")
        return super().__new__(cls)


class ObservableUpDownCounter(_Asynchronous, APIObservableUpDownCounter):
    """Asynchronous instrument whose callbacks report an additive total."""

    def __new__(cls, *args, **kwargs):
        if cls is ObservableUpDownCounter:
            raise TypeError("ObservableUpDownCounter must be instantiated via a meter.")
        return super().__new__(cls)


class Histogram(_Synchronous, APIHistogram):
    """Synchronous instrument for the distribution of recorded values."""

    def __new__(cls, *args, **kwargs):
        if cls is Histogram:
            raise TypeError("Histogram must be instantiated via a meter.")
        return super().__new__(cls)

    def record(
        self,
        amount: float,
        attributes: Attributes = None,
        context: Context | None = None,
    ):
        """Record one value into the distribution.

        Args:
            amount: The value to record. It has to be finite and
                non-negative.
            attributes: Attributes to attach to the measurement, which decide
                which time series within the metric stream it lands in.
                ``None`` means no attributes.
            context: The context to associate with the measurement, which is
                what a trace-based exemplar filter inspects. ``None`` means
                the context current at the moment of the call.
        """
        if not self._is_enabled():
            super().record(amount, attributes=attributes, context=context)
            return

        if not math.isfinite(amount):
            _logger.warning(
                "Record amount %s is not finite on Histogram %s, ignoring measurement.",
                amount,
                self.name,
            )
            return
        if amount < 0:
            _logger.warning(
                "Record amount must be non-negative on Histogram %s.",
                self.name,
            )
            return
        time_unix_nano = time_ns()
        self._measurement_consumer.consume_measurement(
            Measurement(
                amount,
                time_unix_nano,
                self,
                context if context is not None else get_current(),
                attributes,
            )
        )


class Gauge(_Synchronous, APIGauge):
    def __new__(cls, *args, **kwargs):
        if cls is Gauge:
            raise TypeError("Gauge must be instantiated via a meter.")
        return super().__new__(cls)

    def set(
        self,
        amount: float,
        attributes: Attributes = None,
        context: Context | None = None,
    ):
        if not self._is_enabled():
            super().set(amount, attributes=attributes, context=context)
            return

        if not math.isfinite(amount):
            _logger.warning(
                "Set amount %s is not finite on Gauge %s, ignoring measurement.",
                amount,
                self.name,
            )
            return
        time_unix_nano = time_ns()
        self._measurement_consumer.consume_measurement(
            Measurement(
                amount,
                time_unix_nano,
                self,
                context if context is not None else get_current(),
                attributes,
            )
        )


class ObservableGauge(_Asynchronous, APIObservableGauge):
    """Asynchronous instrument whose callbacks report a current value."""

    def __new__(cls, *args, **kwargs):
        if cls is ObservableGauge:
            raise TypeError("ObservableGauge must be instantiated via a meter.")
        return super().__new__(cls)


# Below classes exist to prevent the direct instantiation
class _Counter(Counter):
    pass


class _UpDownCounter(UpDownCounter):
    pass


class _ObservableCounter(ObservableCounter):
    pass


class _ObservableUpDownCounter(ObservableUpDownCounter):
    pass


class _Histogram(Histogram):
    pass


class _Gauge(Gauge):
    pass


class _ObservableGauge(ObservableGauge):
    pass
