# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import base64
import json
from typing import Any


class BytesEncoder(json.JSONEncoder):
    """JSON encoder that represents `bytes` as base64 strings."""

    def default(self, o: Any) -> Any:
        if isinstance(o, bytes):
            return base64.b64encode(o).decode()
        return super().default(o)
