# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=invalid-name,no-self-use

import os
import warnings
from threading import Event, Thread
from time import sleep
from unittest import TestCase, skipUnless
from unittest.mock import MagicMock, Mock, patch

from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics._internal.measurement_consumer import (
    MeasurementConsumer,
    SynchronousMeasurementConsumer,
)
from opentelemetry.sdk.metrics._internal.sdk_configuration import (
    SdkConfiguration,
)
from opentelemetry.sdk.metrics.export import InMemoryMetricReader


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

    @skipUnless(hasattr(os, "register_at_fork"), "requires os.register_at_fork")
    def test_collect_after_fork_with_locks_held(self):
        """Locks held by another thread at fork time must not block collect in the child"""
        timeout = 1
        reader = MagicMock()
        with patch("os.register_at_fork") as register_at_fork:
            consumer = SynchronousMeasurementConsumer(
                SdkConfiguration(
                    exemplar_filter=MagicMock(),
                    resource=MagicMock(),
                    views=MagicMock(),
                ),
                metric_readers=[reader],
            )
        locks_held = Event()
        release_locks = Event()

        def hold_locks():
            # pylint: disable-next=protected-access
            with consumer._lock, consumer._reader_storages[reader]._lock:
                locks_held.set()
                release_locks.wait()

        holder = Thread(target=hold_locks)
        holder.start()
        self.addCleanup(holder.join)
        self.addCleanup(release_locks.set)
        self.assertTrue(locks_held.wait(timeout))

        # The child process has no holder thread, so nothing will release the locks.
        register_at_fork.assert_called_once()
        register_at_fork.call_args.kwargs["after_in_child"]()

        collector = Thread(target=consumer.collect, args=(reader,))
        collector.start()
        collector.join(timeout)
        self.assertFalse(collector.is_alive(), "collect blocked on a lock held at fork time")

    @skipUnless(
        hasattr(os, "fork") and hasattr(os, "register_at_fork"),
        "requires os.fork and os.register_at_fork",
    )
    def test_collect_after_fork_with_collection_locks_held(self):  # pylint: disable=too-many-locals
        """Locks taken while a reader thread collects must not block collect in a forked child"""
        timeout = 1
        reader = InMemoryMetricReader()
        provider = MeterProvider(metric_readers=[reader])
        self.addCleanup(provider.shutdown)
        provider.get_meter("test").create_counter("counter").add(1)

        # pylint: disable=protected-access
        consumer = provider._measurement_consumer
        storage = consumer._reader_storages[reader]
        (view_instrument_match,) = next(iter(storage._instrument_view_instrument_matches.values()))
        (aggregation,) = view_instrument_match._attributes_aggregation.values()
        locks = [
            consumer._lock,
            storage._lock,
            view_instrument_match._lock,
            aggregation._lock,
            aggregation._reservoir._lock,
        ]
        locks_held = Event()
        release_locks = Event()

        def hold_locks():
            for lock in locks:
                lock.acquire()
            locks_held.set()
            release_locks.wait()
            for lock in reversed(locks):
                lock.release()

        holder = Thread(target=hold_locks)
        holder.start()
        self.addCleanup(holder.join)
        self.addCleanup(release_locks.set)
        self.assertTrue(locks_held.wait(timeout))

        with warnings.catch_warnings():
            # Python 3.12+ warns that forking a process with threads may deadlock the child.
            warnings.filterwarnings("ignore", message="This process", category=DeprecationWarning)
            pid = os.fork()
        if pid == 0:
            # The child process has no holder thread, so nothing will release the locks.
            exit_code = 1
            try:
                errors = []

                def collect():
                    try:
                        reader.collect()
                    except Exception as error:  # pylint: disable=broad-exception-caught
                        errors.append(error)

                collector = Thread(target=collect, daemon=True)
                collector.start()
                collector.join(timeout)
                if collector.is_alive():
                    exit_code = 2
                else:
                    exit_code = 3 if errors else 0
            finally:
                os._exit(exit_code)

        _, status = os.waitpid(pid, 0)
        exit_code = os.waitstatus_to_exitcode(status)
        self.assertEqual(
            exit_code,
            0,
            f"forked child exited {exit_code} (2: collect blocked on a lock held at fork time, 3: collect raised)",
        )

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
