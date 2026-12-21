from plynx_sdk import op

from .types import ClipList, ClipRange


@op(title="Return the received interval")
def consume(clip: ClipRange = {"start_ms": 0, "end_ms": 1}) -> ClipRange:  # noqa: B006 - literal port default
    return clip


@op(title="Return the received clip list")
def consume_list(value: ClipList = {"clips": [{"start_ms": 0, "end_ms": 1}]}) -> ClipList:  # noqa: B006
    return value
