# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from opentelemetry.sdk.trace import ConcurrentMultiSpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SpanExporter,
    SpanExportResult,
)


class _Exporter(SpanExporter):
    def export(self, spans):
        for span in spans:
            print(f"EXPORTED:{span.name}")
        return SpanExportResult.SUCCESS

    def shutdown(self):
        print("EXPORTER_SHUTDOWN")


def main() -> None:
    provider = TracerProvider(active_span_processor=ConcurrentMultiSpanProcessor(2))
    provider.add_span_processor(BatchSpanProcessor(_Exporter(), schedule_delay_millis=600000))
    with provider.get_tracer(__name__).start_as_current_span("test-span"):
        pass


if __name__ == "__main__":
    main()
