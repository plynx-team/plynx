"""A custom CLI provider that asks once per session and checks the active work directory."""

import json
import sys
from pathlib import Path
from uuid import uuid4

marker = Path("session")
session = sys.argv[1].removeprefix("--session=")
reply: dict[str, object]
if session:
    assert marker.read_text(encoding="utf-8") == session
    reply = {"status": "completed", "outputs": {"text": "unchanged"}}
else:
    assert not marker.exists()
    session = uuid4().hex
    marker.write_text(session, encoding="utf-8")
    reply = {
        "status": "needs_input",
        "questions": [
            {"id": "confirm", "question": f"Proceed with {session}?", "options": ["yes"]}
        ],
    }
print(json.dumps({"session_id": session, "structured_output": reply}))
