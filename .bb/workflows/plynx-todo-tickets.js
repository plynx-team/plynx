export const meta = {
  name: "plynx-todo-tickets",
  description: "Implement the stages of IMPLEMENTATION_PLAN.md in order, one local commit per stage, then review the branch.",
  inputSchema: {
    type: "object",
    additionalProperties: false,
    properties: {
      savedItemsApi: {
        type: "string",
        description: "Owner's answer to D1: 'approved', or the changes to make. Without it the run stops before stage 5.",
      },
      answers: {
        type: "object",
        additionalProperties: { type: "string" },
        description: "Owner's answers for blocked stages, keyed by stage number, for example {\"3\": \"Use stdout\"}. Also makes a blocked stage run again on resume.",
      },
    },
  },
  phases: [
    { title: "0 Verify IRE-1", detail: "Sonnet 5.6, low" },
    { title: "1 Agent replay", detail: "Opus 5.6, high" },
    { title: "2 Reset keeps inputs", detail: "Sonnet 5.6, high" },
    { title: "3 Progress engine", detail: "Sonnet 5.6, high" },
    { title: "4 Progress UI", detail: "Sonnet 5.6, medium" },
    { title: "5 Saved items core", detail: "Opus 5.6, high. Needs savedItemsApi" },
    { title: "6 Saved items cleanup", detail: "Opus 5.6, high" },
    { title: "7 Retry and count", detail: "Sonnet 5.6, medium" },
    { title: "8 Scratch pack proof", detail: "Sonnet 5.6, medium" },
    { title: "9 Review and full tests", detail: "Opus 5.6, high. The only full test run" },
  ],
};

const input = args || {};
const answers = input.answers || {};
const schema = {
  type: "object",
  additionalProperties: false,
  required: ["status", "head", "summary", "criteria", "checks", "unverified", "question"],
  properties: {
    status: { type: "string", enum: ["passed", "blocked"] },
    head: { type: "string", description: "Full 40-character plynx HEAD" },
    summary: { type: "string" },
    criteria: { type: "string", description: "Each acceptance criterion in scope with its evidence" },
    checks: { type: "string" },
    unverified: { type: "string" },
    question: { type: "string", description: "What the owner must decide when blocked, otherwise empty" },
  },
};

// Commit that added IMPLEMENTATION_PLAN.md.
let head = "01b0432c6de2c8e49f0053f4590380f120cdcefe";
// Commit that revised the plan after stage 1. Stage 2 starts from it.
const revisedHead = "776aca7ad2afa579ab790753822add03419be9e8";
const report = [];

// bb validates model selections only when they are literals in the agent() call.
const run = {
  opusHigh: (prompt, title) => agent(prompt, {
    provider: "claude-code", model: "claude-opus-5-6", reasoningLevel: "high",
    phase: title, label: title, schema: schema,
  }),
  sonnetHigh: (prompt, title) => agent(prompt, {
    provider: "claude-code", model: "claude-sonnet-5-6", reasoningLevel: "high",
    phase: title, label: title, schema: schema,
  }),
  sonnetMedium: (prompt, title) => agent(prompt, {
    provider: "claude-code", model: "claude-sonnet-5-6", reasoningLevel: "medium",
    phase: title, label: title, schema: schema,
  }),
  sonnetLow: (prompt, title) => agent(prompt, {
    provider: "claude-code", model: "claude-sonnet-5-6", reasoningLevel: "low",
    phase: title, label: title, schema: schema,
  }),
};

async function stage(title, worker, task, options) {
  const opts = options || {};
  const id = title.split(" ")[0];
  phase(title);
  const answer = answers[id]
    ? "\nOwner's answer for this stage. It overrides the plan where they differ:\n" + answers[id] + "\n"
    : "";
  // Stages 0 and 1 are finished. Any change to their prompts would run them and all later stages again.
  const testing = opts.finished || opts.review ? "" : `
Do not run the full test suite. Follow "Checks" in the plan: static checks, the quick set and the related tests,
once before the commit, always through run_tests. Name the related test files you chose in "checks".
Do not repeat a check that passed unless you changed something it covers.
Change nothing in /home/khaxis/workspace/plynx-workspace.`;
  const prompt = `PLynx stage ${title}.

Repository: /home/khaxis/workspace/plynx, branch plan/todo-tickets, expected HEAD ${head}.
Before you edit, check the branch, git status and git rev-parse HEAD. Stop as blocked on a different branch or
on changes you cannot explain. If an earlier attempt left partial work for this stage, inspect it and continue.
Never discard edits that are not yours and never repeat a commit.
Ignore .bb/ and any empty dotfiles that a sandbox places in the root, such as .bashrc or .mcp.json.
Never edit, stage or delete them. Stage files by name, never with git add -A.

Read AGENTS.md. In IMPLEMENTATION_PLAN.md read "Rules for every stage"${opts.review ? ", all stages and all tickets" : ", your stage and its ticket"}.
${answer}
${task}${testing}

Do not push, merge, tag, switch the plynx branch, open a PR or start other agents.
Nobody can answer questions while you work. If you need a decision, return blocked and put it in "question".
Run the checks from the plan. If a required check fails, try at most two rounds of fixes, then return blocked.
Never weaken or skip a test to make it pass.
Before you commit, review your diff. Then ${opts.review
    ? "commit any fixes locally, or leave HEAD unchanged if there are none"
    : "make one local plynx commit for this stage. Include the boxes you ticked in IMPLEMENTATION_PLAN.md"}.
Follow the commit style in git log. Leave no uncommitted changes of your own.
Return passed only if you verified the work. Return the full plynx HEAD in either case.`;
  const result = await worker(prompt, title);
  const entry = Object.assign({ stage: title }, result);
  report.push(entry);
  if (result.status !== "passed") {
    log(title + " blocked: " + (result.question || result.summary));
    return false;
  }
  if (!/^[0-9a-f]{40}$/.test(result.head) || (!opts.review && result.head === head)) {
    entry.status = "blocked";
    entry.question = "The stage reported no new commit. Inspect the checkout.";
    log(title + " reported no new commit");
    return false;
  }
  head = result.head;
  log(title + " done at " + head.slice(0, 8) + ". " + result.summary);
  return true;
}

function stopped(reason) {
  return { completed: false, reason: reason, head: head, stages: report };
}

const stages = [
  ["0 Verify IRE-1", run.sonnetLow, `Do Stage 0. The pack is in /home/khaxis/workspace/plynx-workspace on trip_triage.
Change nothing there. Give evidence for each IRE-1 criterion. A criterion without a test is a gap to report,
not a reason to return blocked. The plynx commit contains only ticked boxes and a short note on gaps.`, { finished: true }],

  ["1 Agent replay", run.opusHigh, `Do Stage 1, ticket BUG-ENG-2.
Test the validator repair loop, duplicated runs and a changed stage context explicitly.`, { finished: true }],

  ["2 Reset keeps inputs", run.sonnetHigh, `Do Stage 2, ticket BUG-ENG-3. A reset must keep all inputs.
Cover every row of the ticket's validator table, and resets with and without edits.
In "checks", list every existing test you changed and why.
An earlier attempt was stopped just before its commit. Its uncommitted changes in the checkout are this stage's work.
Review them and continue, do not start over. Its full test run ended with two failures:
- tests/test_video_review.py::test_scoped_renewable_grants_byte_ranges_expiry_and_retention relies on the old
  clearing. Update it as the plan's Traps section says.
- tests/test_wheel.py::test_uvx_serves_ui_in_clean_machine_environment was a fault in the test and is fixed.
All other tests, the static checks and the UI tests passed. After your last edit, run the checks for this stage.`],

  ["3 Progress engine", run.sonnetHigh, `Do Stage 3, ticket FEAT-ENG-14. No UI work.
Test frames split between two chunks and updates from worker threads.`],

  ["4 Progress UI", run.sonnetMedium, `Do Stage 4, ticket FEAT-ENG-14. Save screenshots of Graph and Stepper in Day and
Night themes under ~/.cache/plynx-tests/screenshots/stage-4 and return their paths. Do not commit them.`],

  ["5 Saved items core", run.opusHigh, `Do Stage 5, ticket FEAT-ENG-15. Do not change the node cache key.
Owner's answer to D1 about the proposed API: ${input.savedItemsApi || ""}
Record that answer in the Decisions table.`],

  ["6 Saved items cleanup", run.opusHigh, `Do Stage 6, ticket FEAT-ENG-15. This code deletes user data.
Write the tests for what must be kept before you write any deletion. Use only temporary workspaces.`],

  ["7 Retry and count", run.sonnetMedium, `Do Stage 7, ticket FEAT-ENG-15. Add no run status and no endpoint.
Save screenshots in both themes under ~/.cache/plynx-tests/screenshots/stage-7 and return their paths. Do not commit them.`],

  ["8 Scratch pack proof", run.sonnetMedium, `Do Stage 8 in a scratch workspace under ~/.cache/plynx-tests. Do not commit it.
Commit the ticked boxes, the evidence list, and any fix or test you had to add. An open criterion is something to
report, not a reason to return blocked. Do not close tickets.`],
];

for (const [title, worker, task, options] of stages) {
  if (title.startsWith("5 ") && !(input.savedItemsApi || "").trim()) {
    log("Stopped before stage 5. Resume with savedItemsApi.");
    return stopped("Stages 0-4 are done. Stage 5 needs the owner's answer to D1. Resume with savedItemsApi set to 'approved' or to the changes.");
  }
  if (title.startsWith("2 ")) head = revisedHead;
  if (!(await stage(title, worker, task, options))) {
    return stopped(title + " is blocked. Resume with an entry for this stage in answers.");
  }
}

const reviewed = await stage("9 Review and full tests", run.opusHigh, `Do Stage 9. Review git diff main...HEAD against the plan and the tickets.
Look hardest at saved items that could be lost or wrongly reused, cleanup that could delete too much, reset
recovery, threads in progress reporting, and older runs that must still load. Fix confirmed bugs in scope, each
with a test. Then run every check in the plan, including the full suite, even if you changed nothing. Earlier stages
ran only related tests, so this is the first full run and it can show failures from any stage.
Tick the Stage 9 boxes. Change nothing in /home/khaxis/workspace/plynx-workspace. List remaining risks in "unverified".`, { review: true });

return reviewed
  ? { completed: true, reason: "", head: head, stages: report }
  : stopped("The review is blocked. Resume with an entry for stage 9 in answers.");
