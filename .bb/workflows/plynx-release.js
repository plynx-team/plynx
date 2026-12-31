export const meta = {
  name: "plynx-release",
  description: "Implement PLynx stages 3a–5b in sequence, then review the branch. Local commits only.",
  phases: [
    { title: "3a Reset engine" },
    { title: "3b Reset UI" },
    { title: "4 Native commands" },
    { title: "5a Graph menus" },
    { title: "5b Run menus" },
    { title: "6 Independent review" },
  ],
};

// Each awaited worker gets a new thread in the same checkout. Only pass the commit forward.
const astra = "astra";
const sol = "sol";
const schema = {
  type: "object",
  additionalProperties: false,
  required: ["status", "head", "summary", "checks", "unverified"],
  properties: {
    status: { type: "string", enum: ["passed", "blocked"] },
    head: { type: "string" },
    summary: { type: "string" },
    checks: { type: "string" },
    unverified: { type: "string" },
  },
};
let head = "e63e1f73de5b0361676cb9ae53915364347a5e8d";
const report = [];

async function stage(title, selection, task, review = false) {
  phase(title);
  const prompt = `PLynx stage ${title}. Work only in /home/khaxis/workspace/plynx on plan/approved-backlog.
Before editing verify branch, git status and git rev-parse HEAD. Expected HEAD is ${head}.
The untracked .bb/workflows/plynx-release.js is local orchestration. Ignore it and never stage or edit it.
Stop as blocked on unexpected changes or branch mismatch. On retry inspect any partial work first.
Only continue changes clearly belonging to this stage. Never discard unrelated edits or duplicate a commit.
Read AGENTS.md and IMPLEMENTATION_PLAN.md. Stages 1 and 2 shipped on this branch in e63e1f7
despite unchecked boxes. Skip them. Exclude all items under Hold. No push, merge, branch switch
or extra agents. Leave the temporary plan for the owner's pre-merge cleanup.

${task}

Add regression coverage and matching docs for changes. Check off only criteria verified in your scope.
Follow AGENTS.md before committing, including UI checks when relevant. Run relevant browser scenarios.
If a required check fails, allow two fix and retest rounds, then stop as blocked. Never bypass checks.
Use isolated fixtures for missing external tools. Report unavailable manual hardware/tool checks explicitly.
If blocked, report the specific reason and current HEAD. Otherwise stage only your files, check the diff,
and ${review ? "commit any fixes, or leave HEAD unchanged for a clean review" : "make a local commit for this stage"}.
Verify HEAD and a clean git status except the workflow file. Return the full 40-character HEAD,
brief summary, checks and any unverified cases. Only report passed after verification.`;
  const result = selection === astra
    ? await agent(prompt, {
        provider: "codex", model: "gpt-6.3-astra", reasoningLevel: "high",
        phase: title, label: title, schema: schema,
      })
    : await agent(prompt, {
        provider: "codex", model: "gpt-6.2-sol", reasoningLevel: "high",
        phase: title, label: title, schema: schema,
      });
  if (!result || result.status !== "passed") {
    throw new Error(title + " stopped: " + JSON.stringify(result));
  }
  if (!/^[0-9a-f]{40}$/.test(result.head) || (!review && result.head === head)) {
    throw new Error(title + " did not report a valid new commit. Inspect the checkout.");
  }
  head = result.head;
  report.push({ stage: title, ...result });
  log(title + " " + head + " " + result.summary);
}

await stage("3a Reset engine", astra, `Implement section 3 backend, persistence, REST and CLI.
Support pending edits without roots in Click, planner and API. Reject empty requests.
Test stale previews, write acknowledgement, schema changes, prefill, crash recovery, idempotency
and old reset callers. Regenerate TS types. Leave React changes and browser tests to 3b.`);

await stage("3b Reset UI", sol, `Finish section 3 in both run inspection entry points.
Use the committed API. Share the draft between Graph and Stepper. Cover all Save, Discard,
Cancel and Resume paths, failure retention and repeat reset with speed 0.8 in browser tests.`);

await stage("4 Native commands", sol, `Implement section 4 only. Cover normal execution and replay,
host fallback and pack isolation. Keep uv provisioning unchanged. Never install native tools.
Test with disposable command fixtures and report any real tool checks still outstanding.`);

await stage("5a Graph menus", sol, `Implement section 5 shared accessible menu and all five draft
targets. Test clicked vs selected IDs, undo, placement after zoom, wiring, stage safeguards,
reference copying, themes and keyboard focus. Leave run targets to 5b.`);

await stage("5b Run menus", sol, `Complete section 5 run nodes and both history views using 5a's menu.
Use 3b's reset draft. Test eligibility changes, write acknowledgement, output availability,
copy-only commands, and managing B without navigating away from A.`);

await stage("6 Independent review", astra, `Review git diff main...HEAD against sections 3–5.
Check integration with completed stages 1 and 2 without reimplementing them. Fix confirmed regressions
in scope. Run all required backend and UI checks plus relevant browser scenarios even if no fixes.
Report residual risks and outstanding manual checks. Do not merge or delete the plan.`, true);
return report;
