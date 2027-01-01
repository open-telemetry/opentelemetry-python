# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=invalid-name,no-self-use

from logging import ERROR
from threading import Event, Thread
from time import sleep
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from opentelemetry.metrics import CallbackOptions, Observation
from opentelemetry.sdk.metrics import (
    MeterProvider,
    MetricsTimeoutError,
    ObservableCounter,
)
from opentelemetry.sdk.metrics._internal.exemplar import (
    AlwaysOnExemplarFilter,
    ExemplarFilter,
    ExemplarReservoir,
)
from opentelemetry.sdk.metrics._internal.measurement_consumer import (
    MeasurementConsumer,
    SynchronousMeasurementConsumer,
)
from opentelemetry.sdk.metrics._internal.sdk_configuration import (
    SdkConfiguration,
)
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    InMemoryMetricReader,
)
from opentelemetry.sdk.metrics.view import View


@patch("opentelemetry.sdk.metrics._internal.measurement_consumer.MetricReaderStorage")
class TestSynchronousMeasurementConsumer(TestCase):
    def test_parent(self, _):
        self.assertIsInstance(
            SynchronousMeasurementConsumer(MagicMock(), metric_readers=()),
            MeasurementConsumer,
        )

    def test_creates_metric_reader_storages(self, MockMetricReaderStorage):
        """It should create one MetricReaderStorage per metric reader passed in the SdkConfiguration"""
        reader_mocks = [Mock(_metric_producers=[]) for _ in range(5)]
        SynchronousMeasurementConsumer(
            SdkConfiguration(
                exemplar_filter=Mock(),
                resource=Mock(),
                views=Mock(),
            ),
            metric_readers=reader_mocks,
        )
        self.assertEqual(len(MockMetricReaderStorage.mock_calls), 5)

    def test_measurements_passed_to_each_reader_storage(self, MockMetricReaderStorage):
        reader_mocks = [Mock(_metric_producers=[]) for _ in range(5)]
        reader_storage_mocks = [Mock() for _ in range(5)]
        MockMetricReaderStorage.side_effect = reader_storage_mocks

        consumer = SynchronousMeasurementConsumer(
            SdkConfiguration(
                exemplar_filter=Mock(should_sample=Mock(return_value=False)),
                resource=Mock(),
                views=Mock(),
            ),
            metric_readers=reader_mocks,
        )
        measurement_mock = Mock()
        consumer.consume_measurement(measurement_mock)

        for rs_mock in reader_storage_mocks:
            rs_mock.consume_measurement.assert_called_once_with(measurement_mock, False)

    def test_collect_passed_to_reader_stage(self, MockMetricReaderStorage):
        """Its collect() method should defer to the underlying MetricReaderStorage"""
        reader_mocks = [Mock(_metric_producers=[]) for _ in range(5)]
        reader_storage_mocks = [Mock() for _ in range(5)]
        MockMetricReaderStorage.side_effect = reader_storage_mocks

        consumer = SynchronousMeasurementConsumer(
            SdkConfiguration(
                exemplar_filter=Mock(),
                resource=Mock(),
                views=Mock(),
            ),
            metric_readers=reader_mocks,
        )
        for r_mock, rs_mock in zip(reader_mocks, reader_storage_mocks):
            rs_mock.collect.assert_not_called()
            consumer.collect(r_mock)
            rs_mock.collect.assert_called_once_with()

    def test_collect_calls_async_instruments(self, MockMetricReaderStorage):
        """Its collect() method should invoke async instruments and pass measurements to the
        corresponding metric reader storage"""
        reader_mock = Mock(_metric_producers=[])
        reader_storage_mock = Mock()
        MockMetricReaderStorage.return_value = reader_storage_mock
        consumer = SynchronousMeasurementConsumer(
            SdkConfiguration(
                exemplar_filter=Mock(should_sample=Mock(return_value=False)),
                resource=Mock(),
                views=Mock(),
            ),
            metric_readers=[reader_mock],
        )
        async_instrument_mocks = [MagicMock() for _ in range(5)]
        for i_mock in async_instrument_mocks:
            i_mock.callback.return_value = [Mock()]
            consumer.register_asynchronous_instrument(i_mock)

        consumer.collect(reader_mock)

        # it should call async instruments
        for i_mock in async_instrument_mocks:
            i_mock.callback.assert_called_once()

        # it should pass measurements to reader storage
        self.assertEqual(len(reader_storage_mock.consume_measurement.mock_calls), 5)
        # assert consume_measurement was called with at least 2 arguments the second
        # matching the mocked exemplar filter
        self.assertFalse(reader_storage_mock.consume_measurement.call_args[1])

    def test_collect_timeout(self, MockMetricReaderStorage):
        reader_mock = Mock(_metric_producers=[])
        reader_storage_mock = Mock()
        MockMetricReaderStorage.return_value = reader_storage_mock
        consumer = SynchronousMeasurementConsumer(
            SdkConfiguration(
                exemplar_filter=Mock(),
                resource=Mock(),
                views=Mock(),
            ),
            metric_readers=[reader_mock],
        )

        def sleep_0_05(*args, **kwargs):
            # A generator, like the real _Asynchronous.callback: calling it
            # returns immediately and the body only runs during iteration.
            sleep(0.05)
            yield Mock()

        consumer.register_asynchronous_instrument(Mock(**{"callback.side_effect": sleep_0_05}))

        with self.assertRaises(Exception) as error:
            consumer.collect(reader_mock, timeout_millis=10)

        self.assertIn("Timed out while executing callback", error.exception.args[0])

    @patch("opentelemetry.sdk.metrics._internal.measurement_consumer.CallbackOptions")
    @patch("opentelemetry.sdk.metrics._internal.measurement_consumer.time_ns")
    def test_collect_deadline(self, mock_time_ns, mock_callback_options, MockMetricReaderStorage):
        reader_mock = Mock(_metric_producers=[])
        reader_storage_mock = Mock()
        MockMetricReaderStorage.return_value = reader_storage_mock
        consumer = SynchronousMeasurementConsumer(
            SdkConfiguration(
                exemplar_filter=Mock(),
                resource=Mock(),
                views=Mock(),
            ),
            metric_readers=[reader_mock],
        )

        consumer.register_asynchronous_instrument(Mock(**{"callback.return_value": []}))
        consumer.register_asynchronous_instrument(Mock(**{"callback.return_value": []}))

        # collect start, first remaining_time, post-first callback,
        # second remaining_time, post-second callback
        mock_time_ns.side_effect = [
            0,
            0,
            int(1e9),
            int(1e9),
            int(2e9),
        ]

        consumer.collect(reader_mock)

        callback_options_time_call = mock_callback_options.mock_calls[-1].kwargs["timeout_millis"]

        self.assertLess(
            callback_options_time_call,
            10000,
        )

    def test_collect_timeout_discards_pending_async_measurements_from_earlier_instrument(self, MockMetricReaderStorage):
        reader_mock = Mock(_metric_producers=[])
        reader_storage_mock = Mock()
        MockMetricReaderStorage.return_value = reader_storage_mock
        consumer = SynchronousMeasurementConsumer(
            SdkConfiguration(
                exemplar_filter=Mock(should_sample=Mock(return_value=False)),
                resource=Mock(),
                views=Mock(),
            ),
            metric_readers=[reader_mock],
        )

        fast_measurement = Mock()
        fast_instrument = Mock()
        fast_instrument.name = "fast_counter"
        fast_instrument.callback.return_value = [fast_measurement]

        now_ns = 0
        slow_measurement = Mock()

        def slow_callback(*args, **kwargs):
            nonlocal now_ns
            now_ns += int(20 * 1e6)
            yield slow_measurement

        slow_instrument = Mock()
        slow_instrument.name = "slow_gauge"
        slow_instrument.callback.side_effect = slow_callback

        consumer.register_asynchronous_instrument(fast_instrument)
        consumer.register_asynchronous_instrument(slow_instrument)

        with patch(
            "opentelemetry.sdk.metrics._internal.measurement_consumer.time_ns",
            side_effect=lambda: now_ns,
        ):
            with self.assertRaises(MetricsTimeoutError):
                consumer.collect(reader_mock, timeout_millis=10)

        self.assertEqual(len(reader_storage_mock.consume_measurement.mock_calls), 2)
        reader_storage_mock.discard_async_measurements.assert_called_once_with([fast_instrument, slow_instrument])
        reader_storage_mock.collect.assert_not_called()

    @patch("opentelemetry.sdk.metrics._internal.measurement_consumer.time_ns")
    def test_collect_skips_subsequent_callbacks_when_remaining_time_exhausted(
        self, mock_time_ns, MockMetricReaderStorage
    ):
        reader_mock = Mock(_metric_producers=[])
        reader_storage_mock = Mock()
        MockMetricReaderStorage.return_value = reader_storage_mock
        consumer = SynchronousMeasurementConsumer(
            SdkConfiguration(
                exemplar_filter=Mock(should_sample=Mock(return_value=False)),
                resource=Mock(),
                views=Mock(),
            ),
            metric_readers=[reader_mock],
        )

        first_measurement = Mock()
        first_instrument = Mock()
        first_instrument.name = "first"
        first_instrument.callback.return_value = [first_measurement]

        second_instrument = Mock()
        second_instrument.name = "second"
        second_instrument.callback.return_value = [Mock()]

        consumer.register_asynchronous_instrument(first_instrument)
        consumer.register_asynchronous_instrument(second_instrument)

        # collect start (0), first remaining_time (0 -> 10ms),
        # post-first callback (9ms < 10ms), second remaining_time (10ms -> 0 remaining).
        mock_time_ns.side_effect = [
            0,
            0,
            int(9e6),
            int(10e6),
        ]

        with self.assertRaises(MetricsTimeoutError):
            consumer.collect(reader_mock, timeout_millis=10)

        first_instrument.callback.assert_called_once()
        second_instrument.callback.assert_not_called()
        reader_storage_mock.consume_measurement.assert_called_once_with(first_measurement, False)
        reader_storage_mock.discard_async_measurements.assert_called_once_with([first_instrument])
        reader_storage_mock.collect.assert_not_called()

    def test_collect_timeout_skips_discard_for_instruments_without_measurements(self, MockMetricReaderStorage):
        with self.subTest(case="single_slow_empty_instrument"):
            reader_mock = Mock(_metric_producers=[])
            reader_storage_mock = Mock()
            MockMetricReaderStorage.return_value = reader_storage_mock
            consumer = SynchronousMeasurementConsumer(
                SdkConfiguration(
                    exemplar_filter=Mock(should_sample=Mock(return_value=False)),
                    resource=Mock(),
                    views=Mock(),
                ),
                metric_readers=[reader_mock],
            )

            now_ns = 0

            def slow_empty_callback(*args, **kwargs):
                nonlocal now_ns
                now_ns += int(20 * 1e6)
                return []

            slow_empty_instrument = Mock()
            slow_empty_instrument.name = "slow_empty"
            slow_empty_instrument.callback.side_effect = slow_empty_callback

            consumer.register_asynchronous_instrument(slow_empty_instrument)

            with patch(
                "opentelemetry.sdk.metrics._internal.measurement_consumer.time_ns",
                side_effect=lambda: now_ns,
            ):
                with self.assertRaises(MetricsTimeoutError):
                    consumer.collect(reader_mock, timeout_millis=10)

            reader_storage_mock.consume_measurement.assert_not_called()
            reader_storage_mock.discard_async_measurements.assert_not_called()
            reader_storage_mock.collect.assert_not_called()

        with self.subTest(case="mixed_empty_and_active_instruments"):
            reader_mock = Mock(_metric_producers=[])
            reader_storage_mock = Mock()
            MockMetricReaderStorage.return_value = reader_storage_mock
            consumer = SynchronousMeasurementConsumer(
                SdkConfiguration(
                    exemplar_filter=Mock(should_sample=Mock(return_value=False)),
                    resource=Mock(),
                    views=Mock(),
                ),
                metric_readers=[reader_mock],
            )

            empty_instrument = Mock()
            empty_instrument.name = "empty"
            empty_instrument.callback.return_value = []

            fast_measurement = Mock()
            fast_instrument = Mock()
            fast_instrument.name = "fast"
            fast_instrument.callback.return_value = [fast_measurement]

            now_ns = 0

            def mixed_slow_empty_callback(*args, **kwargs):
                nonlocal now_ns
                now_ns += int(20 * 1e6)
                return []

            slow_empty_instrument = Mock()
            slow_empty_instrument.name = "slow_empty"
            slow_empty_instrument.callback.side_effect = mixed_slow_empty_callback

            consumer.register_asynchronous_instrument(empty_instrument)
            consumer.register_asynchronous_instrument(fast_instrument)
            consumer.register_asynchronous_instrument(slow_empty_instrument)

            with patch(
                "opentelemetry.sdk.metrics._internal.measurement_consumer.time_ns",
                side_effect=lambda: now_ns,
            ):
                with self.assertRaises(MetricsTimeoutError):
                    consumer.collect(reader_mock, timeout_millis=10)

            reader_storage_mock.consume_measurement.assert_called_once_with(fast_measurement, False)
            reader_storage_mock.discard_async_measurements.assert_called_once_with([fast_instrument])
            reader_storage_mock.collect.assert_not_called()


class TestSynchronousMeasurementConsumerConcurrency(TestCase):
    def test_consume_measurement_does_not_acquire_lock(self):
        """consume_measurement must stay lock free on the hot path."""
        with patch("opentelemetry.sdk.metrics._internal.measurement_consumer.MetricReaderStorage"):
            consumer = SynchronousMeasurementConsumer(
                SdkConfiguration(
                    exemplar_filter=Mock(should_sample=Mock(return_value=False)),
                    resource=Mock(),
                    views=Mock(),
                ),
                metric_readers=[Mock()],
            )

        mock_lock = MagicMock()
        # pylint: disable-next=protected-access
        consumer._lock = mock_lock

        consumer.consume_measurement(Mock())

        mock_lock.__enter__.assert_not_called()

    def test_concurrent_changes_to_metric_readers(self):
        timeout = 1
        failure = None
        iteration_started = Event()
        mutation_done = Event()
        iteration_timeout_error = "Timed out waiting for iteration to start"
        mutation_timeout_error = "Timed out waiting for mutation to be done"

        reader = MagicMock()
        reader._instrument_class_cardinality_limit = {}  # pylint: disable=protected-access
        consumer = SynchronousMeasurementConsumer(
            SdkConfiguration(
                exemplar_filter=MagicMock(),
                resource=MagicMock(),
                views=MagicMock(),
            ),
            metric_readers=[reader],
        )

        def _hooked_iter(iterable):
            nonlocal failure

            iterable = iter(iterable)
            iteration_started.set()
            if not mutation_done.wait(timeout):
                failure = mutation_timeout_error
            yield next(iterable, None)
            yield from iterable

        class HookedDict(dict):
            def values(self):
                return _hooked_iter(super().values())

        with patch.object(
            consumer,
            "_reader_storages",
            # pylint: disable-next=protected-access
            HookedDict(consumer._reader_storages),
        ):

            def mutate():
                """Directly mutate _reader_storages after iteration starts"""
                nonlocal failure
                if not iteration_started.wait(timeout):
                    failure = iteration_timeout_error
                # pylint: disable-next=protected-access
                consumer._reader_storages.clear()
                mutation_done.set()

            # Verify that test setup works (direct mutation with no synchronization fails)
            with self.assertRaises(RuntimeError) as cm:
                t = Thread(target=mutate)
                t.start()
                try:
                    consumer.consume_measurement(MagicMock())
                finally:
                    t.join()
            self.assertEqual("dictionary changed size during iteration", str(cm.exception))
            self.assertIsNone(failure)

        # Reset the events for the second scenario
        iteration_started.clear()
        mutation_done.clear()
        failure = None

        with patch.object(
            consumer,
            "_reader_storages",
            # pylint: disable-next=protected-access
            HookedDict(consumer._reader_storages),
        ):

            def add_and_remove_readers():
                """Mutate via the public API while consume_measurement runs"""
                nonlocal failure
                if not iteration_started.wait(timeout):
                    failure = iteration_timeout_error
                reader = MagicMock()
                consumer.add_metric_reader(reader)
                consumer.remove_metric_reader(reader)
                mutation_done.set()

            # The copy-on-write API never mutates the mapping being
            # iterated, so `consume_measurement` completes without raising even
            # though add/remove run concurrently mid-iteration.
            t = Thread(target=add_and_remove_readers)
            t.start()
            try:
                consumer.consume_measurement(MagicMock())
            finally:
                t.join()
            self.assertIsNone(failure)


class TestSynchronousMeasurementConsumerTimeoutIsolation(TestCase):
    @staticmethod
    def _extract_data_points(metrics_data, metric_name):
        data_points = []
        if metrics_data is None:
            return data_points
        for rm in metrics_data.resource_metrics:
            for sm in rm.scope_metrics:
                for metric in sm.metrics:
                    if metric.name == metric_name:
                        data_points.extend(metric.data.data_points)
        return data_points

    @classmethod
    def _extract_metric_values(cls, metrics_data, metric_name):
        return [dp.value for dp in cls._extract_data_points(metrics_data, metric_name)]

    def _run_cumulative_timeout_case(self, factory_name: str) -> None:
        reader = InMemoryMetricReader()
        provider = MeterProvider(metric_readers=[reader], shutdown_on_exit=False)
        self.addCleanup(provider.shutdown)
        meter = provider.get_meter("test.cumulative.timeout")

        now_ns = 0
        total = 100
        slow = True

        def callback(_options: CallbackOptions):
            nonlocal now_ns
            if slow:
                now_ns += int(20 * 1e6)
            return [Observation(total, {"kind": "total"})]

        getattr(meter, factory_name)("jobs_total", callbacks=[callback])

        with patch(
            "opentelemetry.sdk.metrics._internal.measurement_consumer.time_ns",
            side_effect=lambda: now_ns,
        ):
            with self.assertRaises(MetricsTimeoutError):
                reader.collect(timeout_millis=10)

            slow = False
            cycle_2 = reader.get_metrics_data()
            self.assertEqual(self._extract_metric_values(cycle_2, "jobs_total"), [100])

            # Timeout on an already-committed series must also not double-count.
            slow = True
            total = 103
            with self.assertRaises(MetricsTimeoutError):
                reader.collect(timeout_millis=10)

            slow = False
            total = 105
            cycle_3 = reader.get_metrics_data()
            self.assertEqual(self._extract_metric_values(cycle_3, "jobs_total"), [105])

    def test_cumulative_observable_counters_do_not_double_count_after_timeout(self):
        for factory_name in (
            "create_observable_counter",
            "create_observable_up_down_counter",
        ):
            with self.subTest(factory=factory_name):
                self._run_cumulative_timeout_case(factory_name)

    def test_delta_observable_counter_does_not_double_or_emit_negative_delta_after_timeout(
        self,
    ):
        reader = InMemoryMetricReader(preferred_temporality={ObservableCounter: AggregationTemporality.DELTA})
        provider = MeterProvider(metric_readers=[reader], shutdown_on_exit=False)
        self.addCleanup(provider.shutdown)
        meter = provider.get_meter("test.delta.timeout")

        now_ns = 0
        total = 40
        slow_second = True

        def fast_counter_cb(_options: CallbackOptions):
            return [Observation(total, {"service": "api"})]

        def slow_gauge_cb(_options: CallbackOptions):
            nonlocal now_ns
            if slow_second:
                now_ns += int(20 * 1e6)
            return [Observation(1.0)]

        meter.create_observable_counter("requests_total", callbacks=[fast_counter_cb])
        meter.create_observable_gauge("worker_latency", callbacks=[slow_gauge_cb])

        with patch(
            "opentelemetry.sdk.metrics._internal.measurement_consumer.time_ns",
            side_effect=lambda: now_ns,
        ):
            # Timeout before any successful collection.
            with self.assertRaises(MetricsTimeoutError):
                reader.collect(timeout_millis=10)

            slow_second = False
            cycle_1 = reader.get_metrics_data()
            self.assertEqual(self._extract_metric_values(cycle_1, "requests_total"), [40])

            # Timeout after a committed baseline must preserve _previous_value = 40.
            slow_second = True
            total = 100
            with self.assertRaises(MetricsTimeoutError):
                reader.collect(timeout_millis=10)

            slow_second = False
            cycle_2 = reader.get_metrics_data()
            self.assertEqual(self._extract_metric_values(cycle_2, "requests_total"), [60])

            total = 105
            cycle_3 = reader.get_metrics_data()
            self.assertEqual(self._extract_metric_values(cycle_3, "requests_total"), [5])

    def test_timeout_discards_observable_gauge_and_preserves_sync_counter(self):
        reader = InMemoryMetricReader()
        provider = MeterProvider(metric_readers=[reader], shutdown_on_exit=False)
        self.addCleanup(provider.shutdown)
        meter = provider.get_meter("test.gauge.sync")

        sync_counter = meter.create_counter("sync_events")
        sync_counter.add(7)

        now_ns = 0
        slow = True
        gauge_value: float | None = 42

        def gauge_cb(_options: CallbackOptions):
            nonlocal now_ns
            if slow:
                now_ns += int(20 * 1e6)
            if gauge_value is not None:
                return [Observation(gauge_value)]
            return []

        meter.create_observable_gauge("async_gauge", callbacks=[gauge_cb])

        with patch(
            "opentelemetry.sdk.metrics._internal.measurement_consumer.time_ns",
            side_effect=lambda: now_ns,
        ):
            with self.assertRaises(MetricsTimeoutError):
                reader.collect(timeout_millis=10)

            slow = False
            gauge_value = None
            cycle_2 = reader.get_metrics_data()
            self.assertEqual(self._extract_metric_values(cycle_2, "sync_events"), [7])
            self.assertEqual(self._extract_metric_values(cycle_2, "async_gauge"), [])

            # Commit the gauge series, then verify a subsequent timeout clears its pending value.
            gauge_value = 10
            cycle_3 = reader.get_metrics_data()
            self.assertEqual(self._extract_metric_values(cycle_3, "async_gauge"), [10])

            slow = True
            gauge_value = 99
            with self.assertRaises(MetricsTimeoutError):
                reader.collect(timeout_millis=10)

            slow = False
            gauge_value = None
            cycle_4 = reader.get_metrics_data()
            self.assertEqual(self._extract_metric_values(cycle_4, "async_gauge"), [])

    def test_multi_reader_timeout_isolation(self):
        reader_a = InMemoryMetricReader()
        reader_b = InMemoryMetricReader()
        provider = MeterProvider(
            metric_readers=[reader_a, reader_b],
            shutdown_on_exit=False,
        )
        self.addCleanup(provider.shutdown)
        meter = provider.get_meter("test.multireader")

        now_ns = 0
        calls = 0

        def counter_cb(_options: CallbackOptions):
            nonlocal calls, now_ns
            calls += 1
            if calls == 1:
                now_ns += int(20 * 1e6)
            return [Observation(100)]

        meter.create_observable_counter("shared_total", callbacks=[counter_cb])

        with patch(
            "opentelemetry.sdk.metrics._internal.measurement_consumer.time_ns",
            side_effect=lambda: now_ns,
        ):
            with self.assertRaises(MetricsTimeoutError):
                reader_a.collect(timeout_millis=10)

            data_b = reader_b.get_metrics_data()
            data_a = reader_a.get_metrics_data()

            self.assertEqual(self._extract_metric_values(data_b, "shared_total"), [100])
            self.assertEqual(self._extract_metric_values(data_a, "shared_total"), [100])

    def test_timeout_does_not_consume_cardinality_limit_for_uncommitted_attributes(self):
        reader = InMemoryMetricReader(cardinality_limits={ObservableCounter: 1})
        provider = MeterProvider(metric_readers=[reader], shutdown_on_exit=False)
        self.addCleanup(provider.shutdown)
        meter = provider.get_meter("test.cardinality.timeout")

        now_ns = 0
        slow = True

        def counter_cb(_options: CallbackOptions):
            nonlocal now_ns
            if slow:
                now_ns += int(20 * 1e6)
                return [Observation(10, {"k": "timed_out"})]
            return [Observation(20, {"k": "real"})]

        meter.create_observable_counter("bounded_total", callbacks=[counter_cb])

        with patch(
            "opentelemetry.sdk.metrics._internal.measurement_consumer.time_ns",
            side_effect=lambda: now_ns,
        ):
            with self.assertRaises(MetricsTimeoutError):
                reader.collect(timeout_millis=10)

            slow = False
            data = reader.get_metrics_data()
            points = self._extract_data_points(data, "bounded_total")
            self.assertEqual(len(points), 1)
            self.assertEqual(points[0].attributes, {"k": "real"})
            self.assertEqual(points[0].value, 20)

    def test_timeout_discards_pending_exemplars(self):
        class _ToggleExemplarFilter(ExemplarFilter):
            def __init__(self) -> None:
                self.enabled = True

            def should_sample(self, value, time_unix_nano, attributes, context) -> bool:
                return self.enabled

        exemplar_filter = _ToggleExemplarFilter()
        reader = InMemoryMetricReader()
        provider = MeterProvider(
            metric_readers=[reader],
            exemplar_filter=exemplar_filter,
            shutdown_on_exit=False,
        )
        self.addCleanup(provider.shutdown)
        meter = provider.get_meter("test.exemplar.timeout")

        now_ns = 0
        slow = False
        value = 10

        def counter_cb(_options: CallbackOptions):
            nonlocal now_ns
            if slow:
                now_ns += int(20 * 1e6)
            return [Observation(value, {"kind": "total"})]

        meter.create_observable_counter("exemplar_total", callbacks=[counter_cb])

        with patch(
            "opentelemetry.sdk.metrics._internal.measurement_consumer.time_ns",
            side_effect=lambda: now_ns,
        ):
            # Commit initial series.
            cycle_1 = reader.get_metrics_data()
            self.assertEqual(self._extract_metric_values(cycle_1, "exemplar_total"), [10])

            # Timed-out cycle samples an exemplar on the committed aggregation.
            slow = True
            value = 999
            exemplar_filter.enabled = True
            with self.assertRaises(MetricsTimeoutError):
                reader.collect(timeout_millis=10)

            # Next cycle disables exemplar sampling; timed-out exemplar must not leak.
            slow = False
            value = 20
            exemplar_filter.enabled = False
            cycle_2 = reader.get_metrics_data()
            points = self._extract_data_points(cycle_2, "exemplar_total")
            self.assertEqual(len(points), 1)
            self.assertEqual(points[0].value, 20)
            self.assertEqual(points[0].exemplars, [])

    def test_timeout_rollback_isolates_failing_exemplar_reservoir(self):
        fail_collect = False

        class _FailingReservoir(ExemplarReservoir):
            def __init__(self, **_kwargs) -> None:
                pass

            def offer(self, value, time_unix_nano, attributes, context) -> None:
                pass

            def collect(self, point_attributes):
                if fail_collect:
                    raise RuntimeError("reservoir collect failed")
                return []

        reservoir = _FailingReservoir()
        reader = InMemoryMetricReader()
        provider = MeterProvider(
            metric_readers=[reader],
            exemplar_filter=AlwaysOnExemplarFilter(),
            views=[
                View(
                    instrument_name="first_total",
                    exemplar_reservoir_factory=lambda _agg: lambda **_kwargs: reservoir,
                )
            ],
            shutdown_on_exit=False,
        )
        self.addCleanup(provider.shutdown)
        now_ns = 0
        slow = False
        values = [10, 100]

        def first_cb(_options: CallbackOptions):
            return [Observation(values[0], {"kind": "first"})]

        def second_cb(_options: CallbackOptions):
            nonlocal now_ns
            if slow:
                now_ns += int(20 * 1e6)
            return [Observation(values[1], {"kind": "second"})]

        provider.get_meter("test.exemplar.rollback.error").create_observable_counter(
            "first_total", callbacks=[first_cb]
        )
        provider.get_meter("test.exemplar.rollback.error").create_observable_counter(
            "second_total", callbacks=[second_cb]
        )

        with patch(
            "opentelemetry.sdk.metrics._internal.measurement_consumer.time_ns",
            side_effect=lambda: now_ns,
        ):
            # Cycle 1: commit initial series for both instruments.
            data = reader.get_metrics_data()
            self.assertEqual(self._extract_metric_values(data, "first_total"), [10])
            self.assertEqual(self._extract_metric_values(data, "second_total"), [100])

            # Cycle 2: timeout after both instruments emit, while first reservoir fails on collect().
            slow = True
            fail_collect = True
            values = [15, 150]
            with (
                self.assertLogs("opentelemetry.sdk.metrics._internal.aggregation", level=ERROR) as logs,
                self.assertRaises(MetricsTimeoutError),
            ):
                reader.collect(timeout_millis=10)
            self.assertTrue(any("Exception while discarding exemplars" in msg for msg in logs.output))

            # Cycle 3: rollback completed for both instruments despite the failing reservoir.
            slow = False
            fail_collect = False
            values = [20, 120]
            data = reader.get_metrics_data()
            self.assertEqual(self._extract_metric_values(data, "first_total"), [20])
            self.assertEqual(self._extract_metric_values(data, "second_total"), [120])
