# FEAT-UI-1 implementation checklist

A pack widget displays or edits one typed value. Python defines its meaning and validation. The browser owns transient interactions. PLynx owns the draft, submission, and durable result. Built-in and custom packs use the same contract.

**Reference workflow:** upstream op publishes video and suggested intervals → review op opens a checkpoint → user drags handles and previews locally → user clicks PLynx **Submit** → PLynx validates and records the answer → review op replays and emits one `clip` output → frame extraction consumes it. An ordinary workflow input uses the enclosing form’s Save or Run action instead. Read-only inspection has no submit action.

### 1. Declare and discover one typed port

- [x] In the zero-dependency SDK, define a named, versioned JSON value schema, a required Python validator, and an optional explicit widget binding. Support records, lists, and primitive fields needed by both demos. Keep defaults, read-only context, and the saved value distinct. A saved empty value takes precedence over a default.
- [x] Extend static pack discovery to resolve pack-local declarations without importing user code. Register namespaced widget IDs, compatible schema versions, packaged HTML/CSS/JS entry points, and supported views. Reject unresolved or duplicate declarations with actionable errors. Expose the schema, default, widget ID, and an example through `plynx ops <op_id> --json`.
- [x] **Verify:** a pack declares `ClipRange` once. A producer exposes it as one field in its output declaration, and a consumer accepts that whole record by port reference or YAML literal. Existing multi-port `Outputs(TypedDict)` semantics still pass. A renderer binding on one port does not change other ports of the same underlying type.

### 2. Complete a checkpoint headlessly

- [x] Extend SDK checkpoint IPC, engine/store, REST models, and CLI JSON answers with an explicit typed-answer discriminator. Read existing string and batch answers. Freeze schema/version, context, source refs, and relevant pack revision with each occurrence. Suggestions are initial drafts.
- [x] Use one validation path for CLI, agents, and UI. Check JSON shape and size, then execute the pack validator in its isolated environment with the frozen context. Apply the same value validation to bound operation inputs. Return field-level errors. A rejected value or validator timeout leaves the checkpoint open.
- [x] After validation, atomically commit against the still-open occurrence. Handle retries idempotently and reject stale submissions. Replay the recorded value on restart. Include the accepted value in cache identity. If the waiting op’s revision changes, archive and reset the whole op, bypass its cached result, and start a fresh review. Reuse upstream results only when their dependencies still match.
- [x] **Verify:** pause, restart, submit invalid then valid JSON via CLI, and consume the typed output. Reset and choose a different interval. History retains both occurrences. A submission from the old occurrence cannot advance the run.

### 3. Mount widgets and share one draft

- [x] Integrate a sandboxed widget host with `PortInput`, `CheckpointCard`, output previews, and decision history. Scope each frame’s channel to its mounted instance. Supply value, context, view, effective editability, theme, and allowed artifact handles. Accept draft changes only for the current editable field. Release listeners and media resources on unmount. Keep standalone HTML reports on their existing viewer.
- [x] Require at least one of `mini` or `full`. Each declares edit capability. PLynx also checks field/run permissions. Show host-owned **Open in full** whenever full exists, including history. Full-only gets a graph summary. Mini-only gets a usable Stepper presentation. A missing or incompatible renderer falls back to the value/schema editor or read-only display.
- [x] **Verify:** edit in mini, open full, and see the same unsaved draft. Switching views, scrubbing, and playback never submit. Only the host action validates and commits. On error retain the draft. Completed runs allow inspection and playback while rejecting edits.

### 4. Ship a stable styling contract

- [ ] Install a versioned base stylesheet inside the frame. Theme body, labels, native controls, and keyboard focus by default. Expose semantic CSS variables for surfaces, text, accent/error, font families/sizes/weights, line heights, spacing, and border widths/colors/radii. PLynx sets outer margins. Packs use the spacing scale for internal margins, padding, and gaps.
- [ ] Map host theme values centrally. Apply resolved tokens and color scheme before display, then update them in place on Day/Night changes. Preserve names and meanings within a styling API major version, with aliases for deprecated names.
- [ ] **Verify:** an unchanged pack fixture renders in both themes. Switching theme preserves focus, current playback position, and the draft.

### 5. Prove clip review on a real video

- [ ] Bind review media to declared upstream outputs. Persist stable artifact references. Resolve them on open to renewable, read-only access scoped to the artifact, with byte-range reads. Protect open and retained decision references under both cleanup and cache-budget eviction, including archived attempts. Keep partial encodes in attempt scratch space.
- [ ] Implement a pack clip selector with start/end handles, a seekable paused preview, and selection playback. While dragging, coalesce pending seeks to the latest position and settle on release. Save integer milliseconds from the first displayed source frame. Validate `0 <= start_ms < end_ms <= duration_ms`. Extraction uses that same end-exclusive interval. Bind duration and suggestions to the recorded source.
- [ ] **Verify:** use representative footage from the video SfM workflow. Seek near the end, compare preview and extracted timestamps on a source with a nonzero offset, reopen after grant expiry and cleanup, and confirm that review replay reuses preprocessing. Measure scrub latency and proxy size before adding a lower-resolution proxy or thumbnail strip. V1 requires upstream publication of preview files.

### 6. Prove reuse with MIDI Groove Studio

- [ ] Rewrite the example `StepSequencer.pattern` as a structured pack value. Seed new patterns from defaults. Supply the available instrument catalog as context. Persist ordered tracks, stable instrument IDs, step count, and cells. Declare any sound-affecting kit or sample mapping as an operation dependency.
- [ ] **Verify:** toggle a hit in mini, add/remove a track in full, save once, reload from YAML, and produce MIDI. An intentionally removed default track stays removed. Exercise two pattern sizes. Keep sequencer logic in the example pack. Instrument audition is deferred.

### 7. Document and release

- [ ] Make bare `plynx agent-guide` a one-screen guide to op granularity, typed outputs, cache reuse, human review, and task lookup. Give widgets one entry: inspect the op schema to use one; read `--section widgets` to author one. Keep `workflow|pack|run`, add on-demand cache details and an explicit full guide. Keep bundled skills short.
- [ ] In the widget section, ship one runnable pack example covering declaration, validation, drafts, read-only views, theme, and artifact access. Update protocol, architecture, UI style, and pack docs alongside each behavior change. Regenerate API types via `uv run python scripts/gen_ts_types.py`.
- [ ] **Release check:** run the repository [verification commands](AGENTS.md#verification-before-every-commit), browser tests for both demos, and installed-wheel tests for pack assets and guide discovery. Check off milestones after their end-to-end verification passes.

### Implementation prompts and recommended settings

Use one block per fresh agent session, in order. Each block names its prerequisite and proof. The settings are quality-oriented recommendations. Passing the checks determines completion at any effort level.

| Milestone | Model | Reasoning effort | Why |
|---|---|---|---|
| 1. Typed ports and static discovery | `gpt-6.3-astra` | `xhigh` | The first public data contract affects every later milestone. |
| 2. Durable typed answers | `gpt-6.3-astra` | `max` | Independent CLI and HTTP callers, replay, reset, and validation must agree on one durable decision. |
| 3. Widget host and permissions | `gpt-6.3-astra` | `xhigh` | One draft spans several UI entry points and an isolated frame. |
| 4. Styles and compatibility | `gpt-6.2-sol` | `high` | The public CSS contract must work across themes without resetting a widget. |
| 5. Video review and artifact access | `gpt-6.3-astra` | `max` | Browser seeks, retention, and source timestamps need a single integration test. |
| 6. MIDI pack as a second consumer | `gpt-6.3-astra` | `high` | The second pack tests abstraction reuse and data-dependent editing. |
| 7. Agent guide and release verification | `gpt-6.3-astra` | `high` | The installed CLI, wheel, browser, and documentation must agree. |

#### Prompt 1 — Typed ports and static discovery

```text
Implement only milestone 1 of FEAT-UI-1-typed-widgets-checklist.md in the PLynx repository. Read AGENTS.md and the milestone checklist first. Start from the existing SDK, protocol, and pack discovery.

Trace a port from registry/extractor.py and pack_registry.py through workflow validation, op metadata, SDK harness serialization, and downstream input materialization. Start with a fixture pack containing a separate types module, a producer, and a consumer. Use a named versioned record for ClipRange with two required integer fields, start_ms and end_ms. A producer's Outputs has one field named clip of that type. Its JSON value is {"start_ms":1200,"end_ms":3400}. A consumer wired to $producer.clip must receive that whole Python record. Also run it with the equivalent inline YAML mapping.

Use the existing JSON scalar representation and size limit where possible. Add static discovery of named pack types, explicit renderer metadata, a required validator reference, supported schema versions, and packaged mini/full assets with per-view edit capabilities. Keep the SDK stdlib-only. Make the binding explicit so another port of the same Python type can use a different editor or the generic one. Record the supported Python declaration grammar and one working declaration in docs/PROTOCOL.md and the pack guide. Distinguish a missing declaration at authoring time from an unavailable renderer when inspecting an old run.

Proof: run discovery, plynx ops <op_id> --json, plynx validate, and the workflow through the harness. Assert the schema, example, default, widget metadata, one output name, and exact consumer value. Show that discovery does not execute pack code, a malformed declaration names the offending pack/field, a previously valid multi-output op still exposes separate ports, and old scalar types still work. Leave checkpoint submission and UI mounting to later milestones.

Update the matching docs and tests. Report changed entry points, commands run, observed results, and outstanding checks. Tick only verified checklist items and stop at milestone 1.
```

#### Prompt 2 — Durable typed answers

```text
Implement only milestone 2 of FEAT-UI-1-typed-widgets-checklist.md in the PLynx repository. Read AGENTS.md and the milestone checklist first. Confirm the preceding milestone's contracts and tests in the checkout before extending them.

Start with the typed value from M1. Trace plynx_sdk/checkpoint.py and protocol.py, CLI run/resume answer-file handling, server/routes/runs.py, and store/decisions.py through replay. Introduce an explicit typed-answer variant. A JSON object alone cannot identify it because legacy batch answers are objects too. Preserve old single/batch APIs, stored rows, noninteractive runs, and existing answer files. Freeze the schema, validator/pack revision, trusted context and artifact identities with the occurrence. A default or suggestion cannot answer a waiting checkpoint.

Have CLI, pre-supplied agent answers, and HTTP submission use the same shape/size checks and isolated pack validation. Example: with source duration 5000 ms, reject [3400,1200) and [1200,5001), and accept [1200,3400). A widget submits only the proposed value. Duration comes from the frozen request. Return field errors; report validator crash/timeout separately. Run validation outside the database transaction. Commit only after rechecking occurrence, revision, and open status. Identical retried submissions must have one durable effect; a competing different answer cannot overwrite it. Reuse this value validation for literals and resolved upstream inputs before the consumer runs.

Proof: restart the process while waiting; send invalid then valid JSON through CLI and exercise the HTTP path. Check the stored occurrence, replayed Python value, downstream output, and cache key behavior. Race two submissions and reset during validation. Change the relevant pack code/dependency while waiting: supersede the old review, archive the attempt, reset the entire op including prior answers, bypass its result cache, and issue a new occurrence using the installed pack. An old tab must fail. Verify unaffected upstream reuse and retained history. Extend checkpoint/replay tests and test the old wire format. No browser widget is required for this milestone.

Update the matching docs and tests. Report changed entry points, commands run, observed results, and outstanding checks. Tick only verified checklist items and stop at milestone 2.
```

#### Prompt 3 — Widget host and permissions

```text
Implement only milestone 3 of FEAT-UI-1-typed-widgets-checklist.md in the PLynx repository. Read AGENTS.md and the milestone checklist first. Confirm the preceding milestone's contracts and tests in the checkout before extending them.

Start at PortInput.tsx, StageInputForm.tsx, CheckpointCard.tsx, the Graph inspector, previewers, and the existing run-action draft store. Mount a sandboxed pack asset using the M1 registration. Use one small color-value fixture to exercise both a core-provided declaration and an external pack through the same public contract. Preserve the existing standalone HTML-report viewer.

Specify the bridge before wiring it: host supplies initial value/default, immutable context, view size, effective edit permission, and allowed artifact handles; widget emits draft changes. Add lifecycle/cleanup and ready/error handling. Bind messages to the mounted frame and field/occurrence; discard stale or malformed messages. The host alone renders Submit, handles validation errors, and advances a checkpoint. Workflow inputs use the existing enclosing save/run action. Resolve saved value before default using presence, including false, zero and empty collections. Keep playback and local UI gestures out of the submitted value.

Exercise mini-only, full-only, and both. A mini can edit when its declaration AND host permissions allow it. Show “Open in full” whenever full exists, also in read-only history. Supply a compact summary for full-only. For mini-only use its supported view and the generic editor when editing needs one. Failed, missing or incompatible renderers fall back to the saved value/schema. A graph wire remains a wire.

Proof in the browser: change a value in mini, expand, return, and inspect the identical draft. Opening/closing/submitting an invalid draft records zero answers. Correct and submit once. In a completed run both views allow inspection; attempted draft writes are ignored. Test an old frame after reset, a missing widget, and unmount/remount. Stop before adding demo-specific UI.

Update the matching docs and tests. Report changed entry points, commands run, observed results, and outstanding checks. Tick only verified checklist items and stop at milestone 3.
```

#### Prompt 4 — Styles and compatibility

```text
Implement only milestone 4 of FEAT-UI-1-typed-widgets-checklist.md in the PLynx repository. Read AGENTS.md and the milestone checklist first. Confirm the preceding milestone's contracts and tests in the checkout before extending them.

Read docs/UI_STYLE.md, ui/src/index.css and theme.tsx. Inventory existing typography, colors, spacing and control styles. Map them in one host module to a documented, namespaced set of public widget CSS variables. Include text/surface/accent/error colors, sans/mono fonts, sizes, weights, line height, spacing for margins/padding/gaps, border width/color/radius, and visible keyboard focus. The host owns outer placement.

Install a versioned base stylesheet inside the frame before first display. Style ordinary HTML labels, inputs, and buttons by default. A pack should be able to style a grid using only public tokens. Send resolved values and color-scheme on mount and on theme changes; update the existing document in place. Keep internal Tailwind/React classes private. Document token meanings, additive updates, and deprecation aliases.

Proof: use a plain-HTML fixture with a text input and custom grid. Check computed typography, spacing, border, and focus in Day and Night, including a live toggle. Verify the same frame instance, focus, draft and available media position survive the toggle. Establish a v1 pack fixture for future compatibility tests; exercise it unchanged against an additive theme change. Keep real video integration in M5.

Update the matching docs and tests. Report changed entry points, commands run, observed results, and outstanding checks. Tick only verified checklist items and stop at milestone 4.
```

#### Prompt 5 — Video review and artifact access

```text
Implement only milestone 5 of FEAT-UI-1-typed-widgets-checklist.md in the PLynx repository. Read AGENTS.md and the milestone checklist first. Confirm the preceding milestone's contracts and tests in the checkout before extending them.

Deliver a reproducible review flow using public pack APIs. Use the local sibling plynx-workspace/workflows/video_sfm_and_splatting.yaml and its video_sfm/frames.py as the dogfood reference when available. Keep a small portable fixture/test in this repository. Publish source video and proposed intervals upstream. The review op consumes declared ports, opens a typed checkpoint, and returns the accepted range; extraction consumes source plus range. A source filename is resolved through the existing input/artifact flow. Use upstream CAS outputs for generated media; keep partial encodes in attempt scratch.

Resolve only the review's declared artifact handles to renewable, read-only media access scoped to that artifact. Persist the durable ref; obtain access again on reopen or expiry. Verify byte-range reads, including a seek near EOF. Inspect cas/clean.py and budget.py: if existing input/output roots protect all referenced files, reuse them; add retention only for a demonstrated gap. Test a waiting occurrence and a retained archived decision under cleanup and budget eviction.

In full view provide start/end handles, an image/video preview of the dragged boundary, independent playhead, and Play selection. Update draft and displayed time locally, coalesce outstanding seeks, and settle on release. Display the suggested interval without accepting it. Mini may show a still/time range and Open in full. Validate integer milliseconds against the original duration, inclusive start and exclusive end. Align proxies, source timestamps and extracted frames to the first displayed source frame. Clip selection lives in the pack; the host supplies Submit.

Proof: drag both handles, verify rendered frames, then submit once and inspect actual extracted frame timestamps on footage with a nonzero offset. Record seek performance on representative footage. Use a browser-playable proxy if decoding or measured latency requires it; record proxy size and time mapping. Let access expire, reopen and seek, reset the review, select a different clip, and show preprocessing did not rerun. If real footage is unavailable, report exactly which measurement remains open after portable tests pass.

Update the matching docs and tests. Report changed entry points, commands run, observed results, and outstanding checks. Tick only verified checklist items and stop at milestone 5.
```

#### Prompt 6 — MIDI pack as a second consumer

```text
Implement only milestone 6 of FEAT-UI-1-typed-widgets-checklist.md in the PLynx repository. Read AGENTS.md and the milestone checklist first. Confirm the preceding milestone's contracts and tests in the checkout before extending them.

Open examples/workflows/midi_groove_studio.yaml and examples/custom_packs/pedalboard_studio/src/pedalboard_studio/score.py. Convert the demo's pattern input and workflow literal together. Declare DrumPattern and bind its Sequencer renderer through the same protocol used for clips. Model step count and ordered tracks with stable instrument IDs and per-track cells. Provide the available catalog and initial tracks separately. An absent value may use defaults; loading an edited pattern must never restore a removed track. Keep musical choices in the pack, including drum hits, accents/ghosts and any melodic lanes retained by the demo. The old ASCII syntax need not survive this rewrite.

Make the mini grid toggle individual cells and the full editor support adding/removing tracks and editing the pattern. Build from the supplied catalog and dimensions. Validate rectangular track lengths, legal cell values and instrument IDs in Python. Declare kit/sample dependencies when they affect output. Audition is a future local interaction. Use the existing input save/run action; editing this ordinary port cannot open or submit a checkpoint.

Proof: test at least two valid pattern sizes, an invalid row, and deletion of a default instrument. Toggle in mini, add/remove in full, save, reload YAML and compare values. Run the MIDI-producing op and inspect MIDI events for the edited timing/instrument, not just file existence. Confirm headless input works. If the pack needs core changes, identify the general contract gap and add a cross-pack regression before changing the host.

Update the matching docs and tests. Report changed entry points, commands run, observed results, and outstanding checks. Tick only verified checklist items and stop at milestone 6.
```

#### Prompt 7 — Agent guide and release verification

```text
Implement only milestone 7 of FEAT-UI-1-typed-widgets-checklist.md in the PLynx repository. Read AGENTS.md and the milestone checklist first. Confirm the preceding milestone's contracts and tests in the checkout before extending them.

Read docs/AGENT_GUIDE.md, the agent-guide CLI slicer, hatch build hook, bundled author/run skills, tests/test_docs_snippets.py and tests/test_wheel.py. Bare plynx agent-guide should fit one screen with shared rules, task lookup, and one widget entry. Cover operation granularity, typed outputs, cache reuse, and human review. Direct workflow users to plynx ops <op_id> --json; direct widget authors to plynx agent-guide --section widgets. Keep workflow/pack/run selectors, add cache details and an explicit --all path for the complete guide.

Ship one runnable pack example. Its widget section must demonstrate declaring the value and validator, binding it to a port/checkpoint, initializing context/defaults, emitting a draft, respecting read-only mode, receiving themed styles and declared artifacts, and letting PLynx submit. Keep the skill entry points short. Update tests that currently expect the entire guide by default. Keep protocol/API docs, generated TypeScript, pack-author guide and UI style docs aligned with shipped behavior.

Proof: build/install the wheel, exercise guide selectors and --all outside the checkout, inspect the example's schema, discover its packaged assets and run it via the installed CLI. Run repo verification per AGENTS.md and the browser tests for clips and MIDI. Report failures and unverified dogfood measurements. Mark complete only when the corresponding checks pass. This milestone prepares a release; publishing requires a separate request.

Update the matching docs and tests. Report changed entry points, commands run, observed results, and outstanding checks. Tick only verified checklist items and stop at milestone 7.
```
