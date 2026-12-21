from typing import Annotated, TypedDict

from plynx_sdk import Op

from .types import ClipRange, clip_editor


class Produce(Op):
    TITLE = "Produce a clip interval"

    class Outputs(TypedDict):
        clip: Annotated[ClipRange, clip_editor]

    def run(self) -> Outputs:
        return {"clip": {"start_ms": 1200, "end_ms": 3400}}
