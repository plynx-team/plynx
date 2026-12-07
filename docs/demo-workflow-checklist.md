# Demo workflow implementation checklist

Acceptance criteria for `feat/demo-workflow-usability`, reviewed against local `main` at `6d91312`. Checked items have passed verification. Reopen an item when a change or failing check invalidates its result.

## 1. Preserve featured input presets · High effort

- [x] Allow a stage to expose a node input with a YAML literal. Keep the literal in the node when pinning, unpinning, or editing its label. A wired input cannot be pinned. Wiring an exposed input removes its declaration.
- [x] Use the same precedence in CLI, API, Stepper and Graph: explicit run value, authored literal, operation default, then required input. Apply it at launch and later stage gates. Keep file presets workspace-relative and record the effective value and source accurately.
- [x] Test pin/save/reload/unpin with Bach’s 84 BPM, a sample MIDI path, and falsy scalar presets. Test unattended defaults, explicit overrides, deferred inputs, and existing workflows with unbound featured ports. Update protocol, authoring guidance and the existing Unreleased pinning note.

## 2. Make the data audit accurate · Medium effort

- [x] In `data_bundle_pipeline.yaml`, expose the CSV with the existing sample as its preset. Remove `math_calc` and `list_archive`. Wire `$bundle.file_count` directly to a named `TemplateFormat` input and pass its text to the report body. Remove the unconditional VERIFIED claim. Feature the directory in packaging and the report in reporting.
- [x] Run the workflow in a temporary workspace. Assert that the Markdown contains the actual count of files in the produced directory and contains no unresolved port references.

## 3. Curate music and artwork · High effort

- [x] **MIDI groove.** Expose progression, drum pattern, tempo and bars. Make the chord generator the single timing source: return its effective integer BPM and bar count and wire both into the sequencer. Keep 112 BPM and four bars as presets. Test two tempo/length combinations with the demo’s 16-step pattern. Feature the piano roll and mastered WAV in their producing stages.
- [x] **Bach.** Expose source MIDI and tempo with the bundled prelude and 84 BPM as presets. Feature the piano roll and mastered WAV. Keep the existing synth, effects and technical inspection available.
- [x] **Generative art.** Expose palette, zoom and poster title. Feature the poster and remove the demo’s unused metadata audit node. Describe the actual Mandelbrot → filter → poster pipeline in YAML and README.

## 4. Give the podcast one script · Medium effort

- [x] Expose script text and voice. Use the existing `WriteText` op to materialize the script once. Wire its file to both `TextToSpeech.script` and `ShowNotesGenerator.script`. Remove the duplicate narration, transcript and hard-coded chapter times. Feature the mixed WAV in mixing and the Markdown notes in publishing.
- [x] Test with an edited script. Assert that both operations consume the same artifact and the generated transcript matches its contents. Keep transcript verification runnable on Linux.
- [x] Verify native audio on macOS. `test_podcast_edited_script[native-macos]` produced non-silent speech with `say` and checked the stereo mix and transcript.

## 5. Simplify interactive and repair demos · Medium effort

- [x] **Adaptive document review.** Keep the filename and translation repair. Present the deliverable as a *review brief* containing the preferences and document. Expose document text and feature the Markdown brief. Update titles, description and README to match.
- [x] **Maintenance handoff.** Expose the ticket export with the sample preset and feature the draft notice. Explain that the bundled ticket intentionally reaches a repair approval. Verify the sample repair with the existing mock-agent test path.
- [x] **Interactive wizard.** Collect category and role in one `AskQuestions` checkpoint. Feature its Markdown summary in the same stage and require approval at that stage’s end. Feed the exact approved summary into the next stage’s report. Remove the two choice nodes and the formatter. Test one batch, one approval and both answers in the final report.
- [x] **Stage example.** Label `$join.a` “Message” and show it first. Retain Suffix, Ending and both featured results.
- [x] **Foo or woo.** Retain the two nodes. Feature the selected answer and document the wire from the checkpoint to Echo as the lesson.
- [x] **Staged approval.** Retire `examples/workflows/staged.yaml`; retain `tests/fixtures/workflows/staged.yaml`. Point the public approval example and UI smoke coverage at the wizard. Update references that load the retired path.

## 6. Lock packs and verify the catalog · Medium effort

- [x] Generate and track a reproducible `uv.lock` for each example pack: `language_tools`, `media_studio`, `pedalboard_studio`, and `podcast_studio`. Verify each lock from a clean checkout using the pack runner’s dependency sources. Validate every public demo and confirm the missing-lock warnings are gone.
- [x] Update the README catalog to list each of the ten remaining demos once, with its primary controls, featured result and prerequisites. Identify macOS speech and configured agent CLI requirements on the relevant rows.
- [x] Recheck Unreleased against the implemented diff. Run the applicable `AGENTS.md` checks, the changed browser smoke tests, and the artifact assertions from phases 2 and 4. Record any platform-specific verification still pending.

## Verification on December 6, 2026

| Check | Observed result |
| --- | --- |
| Stage inputs | CLI, API and browser tests passed for preset precedence, explicit overrides, deferred gates and saved declarations. |
| Data bundle | The CLI integration test counted the files on disk and matched the count against the generated Markdown. |
| Art and music | Unattended runs produced a 648 × 748 poster, both piano roll PNGs and 44.1 kHz mastered WAVs. The groove lasted 9.7 seconds and Bach lasted 102.5 seconds. |
| Podcast | The portable and native tests passed with leading spaces, an internal blank line and a trailing newline. Both consumers received the same script digest. |
| Approvals and repairs | The wizard completed after one batch answer and one approval. Both repair demos completed with the mock agent. In maintenance handoff, the ticket ran once and the repaired formatter succeeded on its second attempt. |
| Catalog and locks | All ten public workflows validated. The stage example warned about its required Message input. Each of the four example packs passed `uv lock --offline --check` and `uv sync --frozen --no-dev` in a clean copy of the tracked files. |
| Repository checks | 493 Python tests, 250 UI tests and 17 Chromium smoke tests passed on macOS. Ruff lint and formatting, mypy, generated types, UI lint and typecheck, wheel build and wheel tests passed. |

The repair checks used scripted provider responses and exercised the scheduler through completion. Live provider behavior and the earlier development-agent session were outside those runs.
