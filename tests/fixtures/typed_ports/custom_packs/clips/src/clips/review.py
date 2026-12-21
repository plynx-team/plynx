from plynx_sdk import checkpoint_typed, op

from .types import ClipRange


@op(title="Review the proposed interval")
def review(clip: ClipRange, duration_ms: int) -> ClipRange:
    return checkpoint_typed(
        "Choose interval", ClipRange, context={"duration_ms": duration_ms}, suggestion=clip
    )
