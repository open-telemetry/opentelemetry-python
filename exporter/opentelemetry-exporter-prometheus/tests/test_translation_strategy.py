# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from textwrap import dedent

import pytest
from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.core import Metric as PrometheusMetric
from prometheus_client.exposition import choose_encoder
from prometheus_client.openmetrics.exposition import ALLOWUTF8, UNDERSCORES

from opentelemetry.exporter.prometheus import (
    PrometheusMetricReader,
    TranslationStrategy,
    _CustomCollector,
)
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import (
    Metric,
    MetricsData,
    ResourceMetrics,
    ScopeMetrics,
)
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.test.metrictestutil import (
    _generate_gauge,
    _generate_histogram,
    _generate_sum,
)

UESWS = TranslationStrategy.UNDERSCORE_ESCAPING_WITH_SUFFIXES
UESWOS = TranslationStrategy.UNDERSCORE_ESCAPING_WITHOUT_SUFFIXES
NUESWS = TranslationStrategy.NO_UTF8_ESCAPING_WITH_SUFFIXES
NT = TranslationStrategy.NO_TRANSLATION


def _collector(
    metric: Metric,
    strategy: TranslationStrategy,
    prefix: str = "",
    resource: Resource | None = None,
    scope: InstrumentationScope | None = None,
    scope_info_enabled: bool = False,
    resource_attribute_filter=None,
) -> _CustomCollector:
    collector = _CustomCollector(
        disable_target_info=resource is None,
        prefix=prefix,
        scope_info_enabled=scope_info_enabled,
        resource_attribute_filter=resource_attribute_filter,
        translation_strategy=strategy,
    )
    collector.add_metrics_data(
        MetricsData(
            resource_metrics=[
                ResourceMetrics(
                    resource=resource or Resource.get_empty(),
                    scope_metrics=[
                        ScopeMetrics(
                            scope=scope or InstrumentationScope("scope"),
                            metrics=[metric],
                            schema_url="",
                        )
                    ],
                    schema_url="",
                )
            ]
        )
    )
    return collector


def _families(metric: Metric, strategy: TranslationStrategy, **kwargs) -> list[PrometheusMetric]:
    return list(_collector(metric, strategy, **kwargs).collect())


def _scrape_counter(
    strategy: TranslationStrategy,
    *,
    escaping: str = UNDERSCORES,
    accept_header: str | None = None,
) -> str:
    registry = CollectorRegistry()
    reader = PrometheusMetricReader(
        disable_target_info=True,
        scope_info_enabled=False,
        registry=registry,
        translation_strategy=strategy,
    )
    provider = MeterProvider(metric_readers=[reader], resource=Resource.get_empty())
    try:
        counter = provider.get_meter("scope").create_counter("foo.bar", unit="By", description="d")
        counter.add(1, {"a.b": 1})
        if accept_header is not None:
            encoder, _ = choose_encoder(accept_header)
            return encoder(registry).decode()
        return generate_latest(registry, escaping=escaping).decode()
    finally:
        provider.shutdown()


# Mirrors the table in the "Interaction with Translation Strategy" section of the spec:
# a counter named `foo.bar` with unit `By`, scraped with and without `escaping=allow-utf-8`.
@pytest.mark.parametrize(
    ("strategy", "escaping", "expected"),
    [
        (
            UESWS,
            UNDERSCORES,
            """\
            # HELP foo_bar_bytes_total d
            # TYPE foo_bar_bytes_total counter
            foo_bar_bytes_total{a_b="1"} 1.0
            """,
        ),
        (
            UESWS,
            ALLOWUTF8,
            """\
            # HELP foo_bar_bytes_total d
            # TYPE foo_bar_bytes_total counter
            foo_bar_bytes_total{a_b="1"} 1.0
            """,
        ),
        (
            UESWOS,
            UNDERSCORES,
            """\
            # HELP foo_bar d
            # TYPE foo_bar untyped
            foo_bar{a_b="1"} 1.0
            """,
        ),
        (
            UESWOS,
            ALLOWUTF8,
            """\
            # HELP foo_bar d
            # TYPE foo_bar untyped
            foo_bar{a_b="1"} 1.0
            """,
        ),
        (
            NUESWS,
            UNDERSCORES,
            """\
            # HELP foo_bar_bytes_total d
            # TYPE foo_bar_bytes_total counter
            foo_bar_bytes_total{a_b="1"} 1.0
            """,
        ),
        (
            NUESWS,
            ALLOWUTF8,
            """\
            # HELP "foo.bar_bytes_total" d
            # TYPE "foo.bar_bytes_total" counter
            {"foo.bar_bytes_total","a.b"="1"} 1.0
            """,
        ),
        (
            NT,
            UNDERSCORES,
            """\
            # HELP foo_bar d
            # TYPE foo_bar untyped
            foo_bar{a_b="1"} 1.0
            """,
        ),
        (
            NT,
            ALLOWUTF8,
            """\
            # HELP "foo.bar" d
            # TYPE "foo.bar" untyped
            {"foo.bar","a.b"="1"} 1.0
            """,
        ),
    ],
)
def test_spec_counter_table(strategy: TranslationStrategy, escaping: str, expected: str) -> None:
    assert _scrape_counter(strategy, escaping=escaping) == dedent(expected)


@pytest.mark.parametrize(
    ("strategy", "expected_name"),
    [
        (UESWS, "foo_bar_bytes"),
        (UESWOS, "foo_bar"),
        (NUESWS, "foo.bar_bytes"),
        (NT, "foo.bar"),
    ],
)
@pytest.mark.parametrize("is_monotonic_sum", [None, False], ids=["gauge", "non_monotonic_sum"])
def test_gauge_name(strategy: TranslationStrategy, expected_name: str, is_monotonic_sum: bool | None) -> None:
    if is_monotonic_sum is None:
        metric = _generate_gauge("foo.bar", 1, unit="By")
    else:
        metric = _generate_sum("foo.bar", 1, unit="By", is_monotonic=is_monotonic_sum)
    (family,) = _families(metric, strategy)
    assert family.type == "gauge"
    assert family.name == expected_name
    assert [sample.name for sample in family.samples] == [expected_name]


@pytest.mark.parametrize(
    ("strategy", "expected_name"),
    [
        (UESWS, "http_server_request_duration_seconds"),
        (UESWOS, "http_server_request_duration"),
        (NUESWS, "http.server.request.duration_seconds"),
        (NT, "http.server.request.duration"),
    ],
)
def test_histogram_name(strategy: TranslationStrategy, expected_name: str) -> None:
    (family,) = _families(_generate_histogram("http.server.request.duration", unit="s"), strategy)
    assert family.type == "histogram"
    assert family.name == expected_name
    # `_bucket`, `_count` and `_sum` are part of the histogram data model, not translation suffixes.
    assert {sample.name for sample in family.samples} == {
        f"{expected_name}_bucket",
        f"{expected_name}_count",
        f"{expected_name}_sum",
    }


@pytest.mark.parametrize(
    ("strategy", "expected_labels"),
    [
        (UESWS, {"http_request_method": "GET", "cl_1": "v"}),
        (UESWOS, {"http_request_method": "GET", "cl_1": "v"}),
        (NUESWS, {"http.request.method": "GET", "clé-1": "v"}),
        (NT, {"http.request.method": "GET", "clé-1": "v"}),
    ],
)
def test_label_names(strategy: TranslationStrategy, expected_labels: dict[str, str]) -> None:
    metric = _generate_gauge("g", 1, attributes={"http.request.method": "GET", "clé-1": "v"}, unit="")
    (family,) = _families(metric, strategy)
    assert family.samples[0].labels == expected_labels


@pytest.mark.parametrize(
    ("strategy", "expected_name"),
    [
        (UESWS, "m_trique_temp_rature_total"),
        (UESWOS, "m_trique_temp_rature"),
        (NUESWS, "métrique.température_total"),
        (NT, "métrique.température"),
    ],
)
def test_utf8_metric_name(strategy: TranslationStrategy, expected_name: str) -> None:
    (family,) = _families(_generate_sum("métrique.température", 1, unit=""), strategy)
    assert family.samples[0].name == expected_name


@pytest.mark.parametrize(
    ("strategy", "expected_name"),
    [
        (UESWS, "_leading_digit_total"),
        (UESWOS, "_leading_digit"),
        (NUESWS, "1leading.digit_total"),
        (NT, "1leading.digit"),
    ],
)
def test_leading_digit(strategy: TranslationStrategy, expected_name: str) -> None:
    (family,) = _families(_generate_sum("1leading.digit", 1, unit=""), strategy)
    assert family.samples[0].name == expected_name


@pytest.mark.parametrize(
    ("unit", "suffix"),
    [
        ("s", "_seconds"),
        ("m/s", "_meters_per_second"),
        ("%", "_percent"),
        ("{packet}", ""),
        ("1", ""),
        ("", ""),
    ],
)
@pytest.mark.parametrize("strategy", [UESWS, UESWOS, NUESWS, NT])
def test_unit_suffix(strategy: TranslationStrategy, unit: str, suffix: str) -> None:
    (family,) = _families(_generate_gauge("latency", 1, unit=unit), strategy)
    expected_suffix = suffix if strategy in (UESWS, NUESWS) else ""
    assert family.name == f"latency{expected_suffix}"


@pytest.mark.parametrize(
    ("strategy", "expected_name"),
    [
        (UESWS, "requests_total"),
        (UESWOS, "requests_total"),
        (NUESWS, "requests_total"),
        (NT, "requests_total"),
    ],
)
def test_counter_name_already_ending_in_total(strategy: TranslationStrategy, expected_name: str) -> None:
    (family,) = _families(_generate_sum("requests_total", 1, unit=""), strategy)
    assert [sample.name for sample in family.samples] == [expected_name]


@pytest.mark.parametrize(
    ("strategy", "expected_name"),
    [
        (UESWS, "my_app_foo_bar_total"),
        (UESWOS, "my_app_foo_bar"),
        (NUESWS, "my.app_foo.bar_total"),
        (NT, "foo.bar"),
    ],
)
def test_prefix(strategy: TranslationStrategy, expected_name: str) -> None:
    (family,) = _families(_generate_sum("foo.bar", 1, unit=""), strategy, prefix="my.app")
    assert family.samples[0].name == expected_name


@pytest.mark.parametrize(
    ("strategy", "expected_label"),
    [
        (UESWS, "service_name"),
        (UESWOS, "service_name"),
        (NUESWS, "service.name"),
        (NT, "service.name"),
    ],
)
def test_target_info_labels(strategy: TranslationStrategy, expected_label: str) -> None:
    families = _families(
        _generate_gauge("g", 1, unit=""),
        strategy,
        resource=Resource({"service.name": "svc"}),
    )
    target_info = next(family for family in families if family.type == "info")
    assert target_info.samples[0].labels == {expected_label: "svc"}


@pytest.mark.parametrize(
    ("strategy", "expected_resource_label", "expected_scope_label"),
    [
        (UESWS, "service_name", "otel_scope_lib_env"),
        (UESWOS, "service_name", "otel_scope_lib_env"),
        (NUESWS, "service.name", "otel_scope_lib.env"),
        (NT, "service.name", "otel_scope_lib.env"),
    ],
)
def test_resource_and_scope_attribute_labels(
    strategy: TranslationStrategy,
    expected_resource_label: str,
    expected_scope_label: str,
) -> None:
    families = _families(
        _generate_gauge("g", 1, attributes={}, unit=""),
        strategy,
        resource=Resource({"service.name": "svc"}),
        scope=InstrumentationScope("my.scope", "1.0", attributes={"lib.env": "prod"}),
        scope_info_enabled=True,
        resource_attribute_filter=lambda k: k == "service.name",
    )
    gauge = next(family for family in families if family.type == "gauge")
    assert gauge.samples[0].labels[expected_resource_label] == "svc"
    assert gauge.samples[0].labels[expected_scope_label] == "prod"


@pytest.mark.parametrize(
    ("strategy", "accept_header", "expected_metric_line"),
    [
        (UESWS, "text/plain; version=0.0.4", 'foo_bar_bytes_total{a_b="1"} 1.0'),
        (UESWS, "text/plain; version=1.0.0; escaping=allow-utf-8", 'foo_bar_bytes_total{a_b="1"} 1.0'),
        (UESWOS, "text/plain; version=0.0.4", 'foo_bar{a_b="1"} 1.0'),
        (UESWOS, "text/plain; version=1.0.0; escaping=allow-utf-8", 'foo_bar{a_b="1"} 1.0'),
        (NUESWS, "text/plain; version=0.0.4", 'foo_bar_bytes_total{a_b="1"} 1.0'),
        (NUESWS, "text/plain; version=1.0.0; escaping=allow-utf-8", '{"foo.bar_bytes_total","a.b"="1"} 1.0'),
        (NT, "text/plain; version=0.0.4", 'foo_bar{a_b="1"} 1.0'),
        (NT, "text/plain; version=1.0.0; escaping=allow-utf-8", '{"foo.bar","a.b"="1"} 1.0'),
    ],
)
def test_content_negotiation_interaction(
    strategy: TranslationStrategy,
    accept_header: str,
    expected_metric_line: str,
) -> None:
    lines = _scrape_counter(strategy, accept_header=accept_header).splitlines()
    assert lines[-1] == expected_metric_line


def test_default_strategy_matches_existing_behavior() -> None:
    def scrape(**kwargs) -> str:
        registry = CollectorRegistry()
        reader = PrometheusMetricReader(registry=registry, scope_info_enabled=False, **kwargs)
        provider = MeterProvider(metric_readers=[reader], resource=Resource.get_empty())
        counter = provider.get_meter("test").create_counter("http.requests", unit="{request}", description="d")
        counter.add(1, {"http.method": "GET"})
        output = generate_latest(registry).decode()
        provider.shutdown()
        return output

    expected = dedent(
        """\
        # HELP http_requests_total d
        # TYPE http_requests_total counter
        http_requests_total{http_method="GET"} 1.0
        """
    )
    assert scrape() == expected
    assert scrape(translation_strategy=UESWS) == expected
