# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import logging

level = logging.getLogger("opentelemetry").getEffectiveLevel()
print(f"opentelemetry logger level: {logging.getLevelName(level)}")
