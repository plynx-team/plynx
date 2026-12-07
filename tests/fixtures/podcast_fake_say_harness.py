"""Run the node harness with a portable stand-in for macOS speech synthesis."""

import subprocess
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from plynx_sdk.harness import main
from podcast_studio import voice


def fake_say(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
    script = Path(command[command.index("-f") + 1])
    Path("spoken.txt").write_bytes(script.read_bytes())
    output = command[command.index("-o") + 1]
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(44100)
        wav.writeframes(b"\0\0" * 44100)
    return subprocess.CompletedProcess(command, 0, stdout="", stderr="")


if __name__ == "__main__":
    with patch.multiple(
        voice,
        platform=SimpleNamespace(system=lambda: "Darwin"),
        shutil=SimpleNamespace(which=lambda _command: "say"),
        subprocess=SimpleNamespace(run=fake_say),
    ):
        raise SystemExit(main())
