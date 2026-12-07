"""Unit and cross-pack pipeline integration tests for ``podcast_studio`` pack."""

from __future__ import annotations

import platform
import shutil
import wave
from hashlib import sha256
from pathlib import Path

import numpy as np
import pytest
from click.testing import CliRunner
from pedalboard_studio.effects import AudioMixer
from PIL import Image
from plynx.cli import main as cli_main
from plynx.engine import LocalExecutor
from plynx.registry.pack_registry import PackRegistry
from plynx.store import RunStore
from plynx.workflow.models import NodeRef, load_workflow
from plynx.workflow.validator import validate_workflow
from plynx_sdk.protocol import (
    InputFileValue,
    InputsManifest,
    OutputFileValue,
    OutputsManifest,
    ResultFileValue,
    ResultManifest,
    ScalarValue,
)
from podcast_studio.voice import TextToSpeech

ROOT = Path(__file__).resolve().parent.parent
PODCAST_WORKFLOW = ROOT / "examples" / "workflows" / "podcast_producer_macos.yaml"


def test_text_to_speech_synthesis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify TextToSpeech generates 44.1kHz 16-bit PCM WAV on macOS and fails cleanly otherwise."""
    monkeypatch.chdir(tmp_path)
    tts_op = TextToSpeech()
    if platform.system() != "Darwin" or shutil.which("say") is None:
        with pytest.raises(RuntimeError, match="macOS"):
            tts_op.run(text="Hello from non-macOS.", voice="Samantha", rate=180)
        return

    res = tts_op.run(
        text="Hello and welcome to the Plynx podcast. This is a local synthesis test.",
        voice="Samantha",
        rate=180,
    )
    wav_path = res["voiceover"]
    assert wav_path.is_file()
    assert res["character_count"] > 0

    with wave.open(str(wav_path), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 44100
        assert wf.getnframes() > 0


def test_text_to_speech_fails_when_say_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify TextToSpeech raises RuntimeError rather than returning fake fallback audio."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("podcast_studio.voice.platform.system", lambda: "Darwin")
    monkeypatch.setattr("podcast_studio.voice.shutil.which", lambda _name: None)
    with pytest.raises(RuntimeError, match="say"):
        TextToSpeech().run(text="Should fail cleanly.")


@pytest.mark.parametrize(
    "native_audio",
    [
        pytest.param(False, id="portable"),
        pytest.param(
            True,
            id="native-macos",
            marks=pytest.mark.skipif(
                platform.system() != "Darwin" or shutil.which("say") is None,
                reason="Native podcast audio requires macOS 'say'",
            ),
        ),
    ],
)
def test_podcast_edited_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, native_audio: bool
) -> None:
    """Run the demo and compare the two script inputs with the written artifact."""
    if not native_audio:
        fake_harness = ROOT / "tests" / "fixtures" / "podcast_fake_say_harness.py"
        build_harness_cmd = LocalExecutor._build_harness_cmd

        def build_command(
            pack_dir: Path, harness_op: str, node_dir: Path, *, direct_python: bool
        ) -> list[str]:
            command = build_harness_cmd(pack_dir, harness_op, node_dir, direct_python=direct_python)
            if harness_op == "podcast_studio.voice:TextToSpeech":
                module_flag = command.index("-m")
                command[module_flag : module_flag + 2] = [str(fake_harness)]
            return command

        monkeypatch.setattr(LocalExecutor, "_build_harness_cmd", staticmethod(build_command))

    monkeypatch.chdir(tmp_path)
    packs = ROOT / "examples" / "custom_packs"
    (tmp_path / "plynx.yaml").write_text(f'packs: ["{packs.as_posix()}"]\n', encoding="utf-8")
    workflow = tmp_path / PODCAST_WORKFLOW.name
    shutil.copyfile(PODCAST_WORKFLOW, workflow)
    edited_script = "  Today we recorded at the café.\n\nListen for the rain in the next segment.\n"
    result = CliRunner().invoke(
        cli_main,
        ["run", "--non-interactive", "--set", f"write_script.text={edited_script}", str(workflow)],
    )
    assert result.exit_code == 0, result.output
    store = RunStore(tmp_path)
    (run,) = store.list_runs()

    script_dir = store.node_dir(run.id, "write_script")
    script = ResultManifest.from_json((script_dir / "result.json").read_bytes()).outputs["file"]
    assert isinstance(script, ResultFileValue)
    assert script.sha256 == sha256(edited_script.encode("utf-8")).hexdigest()

    for node_id in ("voiceover", "show_notes"):
        node_dir = store.node_dir(run.id, node_id)
        consumed = InputsManifest.from_json((node_dir / "inputs.json").read_bytes()).inputs[
            "script"
        ]
        assert isinstance(consumed, InputFileValue)
        assert consumed.sha256 == script.sha256
        assert (node_dir / consumed.path).read_text(encoding="utf-8") == edited_script

    voice_dir = store.node_dir(run.id, "voiceover")
    voice_outputs = OutputsManifest.from_json((voice_dir / "outputs.json").read_bytes()).outputs
    assert voice_outputs["character_count"] == ScalarValue(value=len(edited_script))
    if native_audio:
        voiceover = voice_outputs["voiceover"]
        assert isinstance(voiceover, OutputFileValue)
        with wave.open(str(voice_dir / voiceover.path), "rb") as wav:
            assert wav.getsampwidth() == 2
            assert np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").any()
    else:
        assert (voice_dir / "workdir" / "spoken.txt").read_text(encoding="utf-8") == edited_script

    notes_dir = store.node_dir(run.id, "show_notes")
    notes_outputs = OutputsManifest.from_json((notes_dir / "outputs.json").read_bytes()).outputs
    assert notes_outputs["chapter_count"] == ScalarValue(value=0)
    notes = notes_outputs["show_notes"]
    assert isinstance(notes, OutputFileValue)
    markdown = (notes_dir / notes.path).read_text(encoding="utf-8")
    assert "### Chapter Markers" not in markdown
    transcript = markdown.split("### Transcript\n\n", 1)[1].split("\n\n### Production Notes", 1)[0]
    assert transcript == f'"{edited_script}"'

    mixer_dir = store.node_dir(run.id, "mixer")
    mixed = OutputsManifest.from_json((mixer_dir / "outputs.json").read_bytes()).outputs[
        "mixed_audio"
    ]
    assert isinstance(mixed, OutputFileValue)
    with wave.open(str(mixer_dir / mixed.path), "rb") as wav:
        assert wav.getframerate() == 44100
        assert wav.getnchannels() == 2
        assert wav.getnframes() > 3 * wav.getframerate()

    visualizer_dir = store.node_dir(run.id, "waveform_visualizer")
    visualizer_outputs = OutputsManifest.from_json(
        (visualizer_dir / "outputs.json").read_bytes()
    ).outputs
    waveform = visualizer_outputs["waveform"]
    assert isinstance(waveform, OutputFileValue)
    with Image.open(visualizer_dir / waveform.path) as img:
        assert img.size == (800, 240)
        assert img.format == "PNG"


def test_podcast_pack_slim_discovery_and_workflow() -> None:
    """Verify slimmed podcast_studio ops and cross-pack podcast_producer_macos.yaml validation."""
    registry = PackRegistry(ROOT)

    # Slimmed podcast_studio has only TextToSpeech and ShowNotesGenerator
    assert registry.get("podcast_studio/voice:TextToSpeech") is not None
    assert registry.get("podcast_studio/notes:ShowNotesGenerator") is not None
    assert registry.get("podcast_studio/music:BGMTrackGenerator") is None
    assert registry.get("podcast_studio/mixer:AudioMixer") is None

    # Shared AudioMixer lives in pedalboard_studio
    assert registry.get("pedalboard_studio/effects:AudioMixer") is not None

    doc = load_workflow(PODCAST_WORKFLOW)
    issues = validate_workflow(doc, registry=registry)
    errors = [issue for issue in issues if issue.severity == "error"]
    assert not errors, f"Workflow validation errors: {errors}"
    script = NodeRef(from_node="write_script", output="file")
    assert doc.nodes["voiceover"].inputs["script"] == script
    assert doc.nodes["show_notes"].inputs["script"] == script
    assert [field.ref for field in doc.stages["voiceover_bgm"].inputs] == [
        "$write_script.text",
        "$voiceover.voice",
    ]
    assert [field.ref for field in doc.stages["mixing"].outputs] == ["$mixer.mixed_audio"]
    assert [field.ref for field in doc.stages["publishing"].outputs] == ["$show_notes.show_notes"]


def test_audio_mixer_stereo_preservation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify AudioMixer preserves stereo when inputs contain stereo audio."""
    monkeypatch.chdir(tmp_path)

    voice_path = tmp_path / "voice.wav"
    with wave.open(str(voice_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes((np.sin(np.linspace(0, 100, 44100)) * 10000).astype(np.int16).tobytes())

    bgm_path = tmp_path / "bgm_stereo.wav"
    with wave.open(str(bgm_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        stereo_data = np.zeros((44100, 2), dtype=np.int16)
        stereo_data[:, 0] = (np.sin(np.linspace(0, 50, 44100)) * 8000).astype(np.int16)
        stereo_data[:, 1] = (np.cos(np.linspace(0, 50, 44100)) * 8000).astype(np.int16)
        wf.writeframes(stereo_data.tobytes())

    mixer = AudioMixer()
    res = mixer.run(track_1=voice_path, track_2=bgm_path, ducking_enabled=True)
    mixed_path = res["mixed_audio"]
    with wave.open(str(mixed_path), "rb") as wf:
        assert wf.getnchannels() == 2, f"Expected 2 channels, got {wf.getnchannels()}"
