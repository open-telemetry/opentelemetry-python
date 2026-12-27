# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from typing_extensions import Never

from opentelemetry.sdk.logs import ConcurrentMultiLogRecordProcessor, LoggerProvider
from opentelemetry.sdk.logs.export import (
    BatchLogRecordProcessor,
    LogRecordExporter,
    LogRecordExportResult,
)


class _Exporter(LogRecordExporter):
    def export(self, batch):
        for record in batch:
            print(f"EXPORTED:{record.log_record.body}")
        return LogRecordExportResult.SUCCESS

    def shutdown(self, timeout_millis: float = 30_000, **_kwargs: Never) -> None:
        print("EXPORTER_SHUTDOWN")

    def force_flush(self, timeout_millis=30000):
        return True


def main() -> None:
    provider = LoggerProvider(multi_log_record_processor=ConcurrentMultiLogRecordProcessor(2))
    provider.add_log_record_processor(BatchLogRecordProcessor(_Exporter(), schedule_delay_millis=600000))
    logger = provider.get_logger(__name__)
    logger.emit(body="test-log")


if __name__ == "__main__":
    main()
