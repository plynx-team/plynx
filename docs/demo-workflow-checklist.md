# Demo workflow implementation checklist

Work in phase order on `feat/demo-workflow-usability`. Each prompt refers to this file. Mark a box complete after verifying its acceptance criteria. Follow `AGENTS.md`, update matching docs with each behavior change, and record shipped changes under `CHANGELOG.md` → Unreleased. Keep secondary controls and diagnostic outputs available in the inspector.

## 1. Preserve featured input presets · High effort

- [x] Allow a stage to expose a node input with a YAML literal. Keep the literal in the node when pinning, unpinning, or editing its label. A wired input cannot be pinned. Wiring an exposed input removes its declaration.
- [x] Use the same precedence in CLI, API, Stepper and Graph: explicit run value, authored literal, operation default, then required input. Apply it at launch and later stage gates. Keep file presets workspace-relative and record the effective value and source accurately.
- [x] Test pin/save/reload/unpin with Bach’s 84 BPM, a sample MIDI path, and falsy scalar presets. Test unattended defaults, explicit overrides, deferred inputs, and existing workflows with unbound featured ports. Update protocol, authoring guidance and the existing Unreleased pinning note.

**Prompt** — Implement phase 1 of `docs/demo-workflow-checklist.md`. Trace one preset from editor mutation through validation, stage descriptors, execution and recorded history. Verify the listed cases and check off the phase.

## 2. Make the data audit accurate · Medium effort

- [x] In `data_bundle_pipeline.yaml`, expose the CSV with the existing sample as its preset. Remove `math_calc` and `list_archive`. Wire `$bundle.file_count` directly to a named `TemplateFormat` input and pass its text to the report body. Remove the unconditional VERIFIED claim. Feature the directory in packaging and the report in reporting.
- [x] Run the workflow in a temporary workspace. Assert that the Markdown contains the actual count of files in the produced directory and contains no unresolved port references.

**Prompt** — Implement phase 2 of `docs/demo-workflow-checklist.md`. Verify the report against the generated bundle in an end-to-end test, then check off the phase.

## 3. Curate music and artwork · High effort

- [x] **MIDI groove.** Expose progression, drum pattern, tempo and bars. Make the chord generator the single timing source: return its effective integer BPM and bar count and wire both into the sequencer. Keep 112 BPM and four bars as presets. Test two tempo/length combinations with the demo’s 16-step pattern. Feature the piano roll and mastered WAV in their producing stages.
- [x] **Bach.** Expose source MIDI and tempo with the bundled prelude and 84 BPM as presets. Feature the piano roll and mastered WAV. Keep the existing synth, effects and technical inspection available.
- [x] **Generative art.** Expose palette, zoom and poster title. Feature the poster and remove the demo’s unused metadata audit node. Describe the actual Mandelbrot → filter → poster pipeline in YAML and README.

**Prompt** — Implement phase 3 of `docs/demo-workflow-checklist.md`. Test shared timing in the score pack, validate all three workflows, and verify their declared controls and featured artifacts. Check off the phase.

## 4. Give the podcast one script · Medium effort

- [x] Expose script text and voice. Use the existing `WriteText` op to materialize the script once. Wire its file to both `TextToSpeech.script` and `ShowNotesGenerator.script`. Remove the duplicate narration, transcript and hard-coded chapter times. Feature the mixed WAV in mixing and the Markdown notes in publishing.
- [x] Test with an edited script. Assert that both operations consume the same artifact and the generated transcript matches its contents. Keep transcript verification runnable on Linux.
- [ ] Verify native audio on macOS. `test_podcast_edited_script[native-macos]` requires macOS `say` and was skipped in phase 6 on Linux.

**Prompt** — Implement phase 4 of `docs/demo-workflow-checklist.md`. Verify script wiring and generated notes with changed text. Report the native macOS test result or its availability, then mark the verified items.

## 5. Simplify interactive and repair demos · Medium effort

- [x] **Adaptive document review.** Keep the filename and translation repair. Present the deliverable as a *review brief* containing the preferences and document. Expose document text and feature the Markdown brief. Update titles, description and README to match.
- [x] **Maintenance handoff.** Expose the ticket export with the sample preset and feature the draft notice. Explain that the bundled ticket intentionally reaches a repair approval. Verify the sample repair with the existing mock-agent test path.
- [x] **Interactive wizard.** Collect category and role in one `AskQuestions` checkpoint. Feature its Markdown summary in the same stage and require approval at that stage’s end. Feed the exact approved summary into the next stage’s report. Remove the two choice nodes and the formatter. Test one batch, one approval and both answers in the final report.
- [x] **Stage example.** Label `$join.a` “Message” and show it first. Retain Suffix, Ending and both featured results.
- [x] **Foo or woo.** Retain the two nodes. Feature the selected answer and document the wire from the checkpoint to Echo as the lesson.
- [x] **Staged approval.** Retire `examples/workflows/staged.yaml`; retain `tests/fixtures/workflows/staged.yaml`. Point the public approval example and UI smoke coverage at the wizard. Update references that load the retired path.

**Prompt** — Implement phase 5 of `docs/demo-workflow-checklist.md`. Cover all six named workflows, exercise the approval and repair paths, and update affected browser tests. Check off the verified items.

## 6. Lock packs and verify the catalog · Medium effort

- [x] Generate and track a reproducible `uv.lock` for each example pack: `language_tools`, `media_studio`, `pedalboard_studio`, and `podcast_studio`. Verify each lock from a clean checkout using the pack runner’s dependency sources. Validate every public demo and confirm the missing-lock warnings are gone.
- [x] Update the README catalog to list each of the ten remaining demos once, with its primary controls, featured result and prerequisites. Identify macOS speech and configured agent CLI requirements on the relevant rows.
- [x] Recheck Unreleased against the implemented diff. Run the applicable `AGENTS.md` checks, the changed browser smoke tests, and the artifact assertions from phases 2 and 4. Record any platform-specific verification still pending.

**Prompt** — Implement phase 6 of `docs/demo-workflow-checklist.md`. Verify locks, catalog entries, changelog and acceptance tests against the final branch. Report pass/fail by check and leave outstanding items open.
