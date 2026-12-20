"""Run one declared pack validator using the pack interpreter."""

from __future__ import annotations

import contextlib
import importlib
import json
import sys

from plynx_sdk.values import validate_value


def main() -> int:
    request, value = json.load(sys.stdin)
    module, name = request["validator"].split(":")
    output = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        validator = getattr(importlib.import_module(module), name)
        try:
            validate_value(value, request["json_schema"], validator, request["context"], "value")
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}), file=output)
            return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
