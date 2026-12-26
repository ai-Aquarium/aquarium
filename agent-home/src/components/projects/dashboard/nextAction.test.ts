import { describe, expect, it } from "vitest";

import {
  NOW,
  board,
  card,
  link,
  output,
  playbook,
  project,
  run,
} from "@/components/projects/dashboard/__fixtures__/dashboard";
import { RUN_STALL_SECONDS, agentTriageCards, runStalled } from "@/components/projects/dashboard/derive";
import {
  NEEDS_YOU_ORDER,
  isMutation,
  needsYouItems,
  nextAction,
} from "@/components/projects/dashboard/nextAction";
import type { ReadinessItem } from "@/components/projects/readiness";
import type { ProjectBoardView, ProjectDetail, ProjectPlaybookResponse } from "@/types";

const PB = playbook();

const UNMET = (key: ReadinessItem["key"], extra: Partial<ReadinessItem> = {}): ReadinessItem => ({
  key,
  label: key,
  ok: false,
  hint: `fix ${key}`,
  anchor: `?tab=${key}`,
  ...extra,
});

function hero(
  p: ProjectDetail,
  b: ProjectBoardView | null = board(),
  readiness: ReadinessItem[] = [],
  pb: ProjectPlaybookResponse | null = PB,
) {
  return nextAction(p, b, readiness, pb, NOW);
}

const RUNNING = run({ run_no: 2, status: "running", started_at: NOW - 2 * 3_600, ended_at: null });
const AGENT_TRIAGE = [
  card({ id: "t1", status: "triage", title: "Produce four MOUs", created_by: "default" }),
  card({ id: "t2", status: "triage", title: "Re-verify clauses", created_by: "worker" }),
  card({ id: "t3", status: "triage", title: "Upload v2 set" }),
];

describe("runStalled (mirrors projects_api._run_stalled)", () => {
  it("is false for a run that is not running, or with no cards", () => {
    expect(runStalled(run({ status: "waiting" }), board(card({ status: "blocked" })), NOW)).toBe(false);
    expect(runStalled(RUNNING, board(), NOW)).toBe(false);
    expect(runStalled(RUNNING, null, NOW)).toBe(false);
  });

  it("is false while any card is running or ready", () => {
    expect(runStalled(RUNNING, board(card({ status: "running" }), card({ id: "b", status: "blocked" })), NOW)).toBe(false);
    expect(runStalled(RUNNING, board(card({ status: "ready" })), NOW)).toBe(false);
  });

  it("is true at once when a card is blocked and nothing can move", () => {
    const fresh = { ...RUNNING, started_at: NOW - 5 };
    expect(runStalled(fresh, board(card({ status: "blocked" }), card({ id: "d", status: "done" })), NOW)).toBe(true);
  });

  it("is true only after the stall window when cards are parked elsewhere", () => {
    const b = board(card({ status: "triage" }));
    expect(runStalled({ ...RUNNING, started_at: NOW - RUN_STALL_SECONDS + 10 }, b, NOW)).toBe(false);
    expect(runStalled({ ...RUNNING, started_at: NOW - RUN_STALL_SECONDS - 10 }, b, NOW)).toBe(true);
  });

  it("trusts the server's flag when the payload carries one", () => {
    expect(runStalled({ ...RUNNING, stalled: true }, board(card({ status: "running" })), NOW)).toBe(true);
    expect(runStalled({ ...RUNNING, stalled: false }, board(card({ status: "blocked" })), NOW)).toBe(false);
    expect(runStalled({ ...RUNNING, status: "done", stalled: true }, null, NOW)).toBe(false);
  });
});

describe("agentTriageCards", () => {
  it("keeps the agent's cards, drops ones a person filed and the run's own held cards", () => {
    const p = project();
    const b = board(
      ...AGENT_TRIAGE,
      card({ id: "mine", status: "triage", created_by: "yan" }),
      card({ id: "held", status: "triage", created_by: "projects" }),
      card({ id: "todo", status: "todo", created_by: "default" }),
    );
    expect(agentTriageCards(p, b).map((t) => t.id)).toEqual(["t1", "t2", "t3"]);
  });

  it("drops an open run's own step cards, which the run releases itself, unless the project is manual", () => {
    const b = board(
      card({ id: "step", status: "triage", created_by: "admin", run_no: 4 }),
      card({ id: "orphan", status: "triage", created_by: "admin", run_no: 3 }),
    );
    const runs = [run({ run_no: 4, status: "running", ended_at: null }), run({ run_no: 3 })];
    expect(agentTriageCards(project({ runs }), b).map((t) => t.id)).toEqual(["orphan"]);
    expect(agentTriageCards(project({ runs, autonomy: "manual" }), b).map((t) => t.id)).toEqual([
      "step",
      "orphan",
    ]);
  });
});

describe("nextAction priority", () => {
  it("(a) a waiting run comes first, with Continue", () => {
    const p = project({ runs: [run({ run_no: 4, status: "waiting", ended_at: null })] });
    const h = hero(p, board(...AGENT_TRIAGE, card({ id: "b", status: "blocked" })));
    expect(h.state).toBe("waiting");
    expect(h.primary.intent).toEqual({ kind: "continue_run", runNo: 4 });
    expect(h.primary.label).toBe("Continue run 4");
    expect(h.needsPerson).toBe(true);
  });

  it("(a) a running run held at its checkpoint asks for Continue, not stalled", () => {
    const held = run({ run_no: 2, status: "running", started_at: NOW - 7_200, ended_at: null, awaiting_continue: true, checkpoint_title: "Lock inputs" });
    const h = hero(project({ runs: [held] }), board(card({ status: "todo" })));
    expect(h.state).toBe("waiting");
    expect(h.primary.intent).toEqual({ kind: "continue_run", runNo: 2 });
    expect(h.why).toContain("Lock inputs");
  });

  it("(a) a named phase gate surfaces gate_name and gate_criteria in Needs you", () => {
    const held = run({
      run_no: 2,
      status: "running",
      started_at: NOW - 7_200,
      ended_at: null,
      awaiting_continue: true,
      checkpoint_title: "Produce mockups",
      gate_name: "Design Sign-off",
      gate_criteria: "Confirm mobile breakpoints",
    });
    const h = hero(project({ runs: [held] }), board(card({ status: "todo" })));
    expect(h.state).toBe("waiting");
    expect(h.headline).toContain("Design Sign-off");
    expect(h.why).toContain("Design Sign-off");
    expect(h.why).toContain("Confirm mobile breakpoints");
  });

  it("(a) a stalled run is never reported as fine", () => {
    const p = project({ runs: [RUNNING] });
    const h = hero(p, board(card({ status: "blocked", title: "Waiting on tone" })));
    expect(h.state).toBe("stalled");
    expect(h.tone).toBe("danger");
    expect(h.headline).toBe("Run 2 has stalled");
    expect(h.headline).not.toMatch(/nothing needed/i);
    expect(h.needsPerson).toBe(true);
  });

  it("(a) a stalled run caused by the agent's triage cards leads with approving them", () => {
    const p = project({ runs: [RUNNING] });
    const h = hero(p, board(...AGENT_TRIAGE, card({ id: "d", status: "done" })));
    expect(h.state).toBe("stalled");
    expect(h.tone).toBe("danger");
    expect(h.primary.label).toBe("Approve 3 cards & resume work");
    expect(h.primary.pendingLabel).toBe("Approving…");
    // A run is open, so no new run is started — approving un-sticks it.
    expect(h.primary.intent).toEqual({ kind: "approve_cards", taskIds: ["t1", "t2", "t3"], startRun: false });
    expect(h.why).toMatch(/^Run 2 stalled:/);
  });

  it("(a) the latest run failed and nothing is open: resume it", () => {
    const p = project({ cadence: "repeatable", runs: [run({ run_no: 1 }), run({ run_no: 2, status: "failed", outcome: "Drive refused upload" })] });
    const h = hero(p);
    expect(h.state).toBe("failed");
    expect(h.tone).toBe("danger");
    expect(h.why).toBe("Drive refused upload");
    expect(h.primary.intent).toEqual({ kind: "resume_run", runNo: 2 });
  });

  it("(a) a failed one-off retries through the task route", () => {
    const p = project({ cadence: "one_off", runs: [run({ run_no: 2, status: "failed" })] });
    expect(hero(p).primary.intent).toEqual({ kind: "retry_task" });
  });

  it("(b) agent triage cards with no run open: approve, then start one run", () => {
    const p = project({ runs: [run({ run_no: 2 })] });
    const h = hero(p, board(...AGENT_TRIAGE));
    expect(h.state).toBe("needs_you");
    expect(h.primary.label).toBe("Approve 3 cards & resume work");
    expect(h.primary.intent).toEqual({ kind: "approve_cards", taskIds: ["t1", "t2", "t3"], startRun: true });
    expect(h.primary.effect).toBe("Moves 3 cards to Ready, then starts run 3.");
  });

  it("(b) does not promise to resume work when the project can't run yet", () => {
    const p = project({ runs: [run({ run_no: 2 })] });
    const h = hero(p, board(AGENT_TRIAGE[0]), [UNMET("plan", { tab: "plan" })]);
    expect(h.primary.label).toBe("Approve 1 card");
    expect(h.primary.intent).toMatchObject({ startRun: false });
    const paused = hero(project({ status: "paused", runs: [run()] }), board(AGENT_TRIAGE[0]));
    expect(paused.primary.intent).toMatchObject({ startRun: false });
  });

  it("(b) outranks (c) blocked cards", () => {
    const p = project({ runs: [run()] });
    const h = hero(p, board(card({ id: "b", status: "blocked" }), AGENT_TRIAGE[0]));
    expect(h.key).toBe("triage");
  });

  it("(c) blocked cards: highest priority first; the kind picks the verb", () => {
    const p = project({ runs: [run()] });
    const b = board(
      card({ id: "low", status: "blocked", priority: 1, title: "Low" }),
      card({ id: "high", status: "blocked", priority: 5, title: "High", block_kind: "needs_input" }),
    );
    const h = hero(p, b);
    expect(h.key).toBe("blocked:high");
    expect(h.primary.intent).toEqual({ kind: "open_card", taskId: "high" });
    const items = needsYouItems({ project: p, board: b, readiness: [], playbook: PB, now: NOW });
    const low = items.find((i) => i.key === "blocked:low");
    expect(low?.action.intent).toEqual({ kind: "unblock_card", taskId: "low" });
    expect(low?.action.label).toBe("Retry");
  });

  it("(c) the open run's blocked card outranks an older board block", () => {
    const p = project({ runs: [RUNNING] }); // run 2
    const b = board(
      card({ id: "w", status: "running" }), // the run is still moving, so no stalled-hero
      card({ id: "old", status: "blocked", priority: 9, title: "Old", run_no: null, blocked_at: NOW - 6 * 86_400 }),
      card({ id: "new", status: "blocked", priority: 1, title: "New", run_no: 2, blocked_at: NOW - 60 }),
    );
    expect(hero(p, b).key).toBe("blocked:new");
  });

  it("(c) labels a blocked card with its run, its ask and its age", () => {
    const p = project({ runs: [RUNNING] });
    const b = board(
      card({
        id: "a",
        status: "blocked",
        run_no: 2,
        blocked_at: NOW - 3 * 3_600,
        block_kind: "needs_input",
        block_reason: "Reconnect Jensen (NEW), then unblock me",
      }),
      card({ id: "o", status: "blocked", run_no: null, blocked_at: NOW - 6 * 86_400 }),
    );
    const items = needsYouItems({ project: p, board: b, readiness: [], playbook: PB, now: NOW });
    const inRun = items.find((i) => i.key === "blocked:a");
    expect(inRun?.tone).toBe("warning");
    expect(inRun?.detail).toContain("run 2");
    expect(inRun?.detail).toContain("Reconnect Jensen (NEW), then unblock me");
    expect(inRun?.detail).toContain("asked 3h ago");
    const orphan = items.find((i) => i.key === "blocked:o");
    expect(orphan?.detail).toContain("not part of run 2");
    expect(orphan?.detail).toContain("blocked 6d ago");
  });

  it("(c) a run's card blocked under a closed run still names that run", () => {
    const p = project({ runs: [run({ run_no: 4, status: "done", ended_at: NOW - 3_600 })] });
    const b = board(card({ id: "a", status: "blocked", run_no: 1, blocked_at: NOW - 60 }));
    const items = needsYouItems({ project: p, board: b, readiness: [], playbook: PB, now: NOW });
    expect(items.find((i) => i.key === "blocked:a")?.detail).toContain("run 1");
  });

  it("(d) delivered outputs go to the Outputs tab", () => {
    const p = project({ runs: [run()], outputs: [output({ status: "delivered", delivered_at: NOW })] });
    const h = hero(p);
    expect(h.key).toBe("outputs");
    expect(h.primary.intent).toEqual({ kind: "navigate", tab: "outputs" });
    expect(h.headline).toBe("1 delivered output isn't accepted yet");
  });

  it("(d) names the run that delivered the output", () => {
    const delivered = (runNo: number, at: number) => ({
      id: `d${runNo}`, output_id: "out_1", run_id: `r${runNo}`, run_no: runNo, task_id: null,
      link_kind: null, link_ref: null, profile: null, label: null, note: null, delivered_at: at,
    });
    const out = output({ status: "delivered", delivered_at: NOW, deliveries: [delivered(11, NOW - 60)] });
    const working = project({ runs: [run({ run_no: 12, status: "running" }), run({ run_no: 11 })], outputs: [out] });
    const item = needsYouItems({ project: working, board: null, readiness: [], playbook: PB, now: NOW })
      .find((i) => i.key === "outputs")!;
    expect(item.title).toBe("Run 11's “4 MOUs in docx” isn't accepted yet");
    expect(item.detail).toBe("Run 12 is making a newer one — you can wait for it.");
    expect(item.action.label).toBe("Review Run 11's output");

    const replaced = project({
      runs: [run({ run_no: 12 }), run({ run_no: 11 })],
      outputs: [{ ...out, deliveries: [delivered(11, NOW - 60), delivered(12, NOW)] }],
    });
    const h = hero(replaced);
    expect(h.headline).toBe("Run 12's “4 MOUs in docx” isn't accepted yet");
    expect(h.why).toBe("Replaces Run 11's unaccepted output — accepting Run 12's is enough.");
  });

  it("(d) prefers the server's rollup when present", () => {
    const p = project({
      runs: [run()],
      output_rollup: { total: 3, required: 3, delivered: 2, accepted: 0, awaiting_acceptance: 2 },
    });
    expect(hero(p).headline).toBe("2 delivered outputs aren't accepted yet");
  });

  it("(e) optional inputs never take the primary action — during a run or before one", () => {
    // During an open run without inputs, progress is shown instead of Add inputs.
    const runningNoInputs = project({ runs: [RUNNING], links: {} });
    const runningHero = hero(
      runningNoInputs,
      board(
        card({ id: "d1", status: "done", run_no: 2, title: "Capture prices" }),
        card({ id: "r1", status: "running", run_no: 2, title: "Build PDF" }),
        card({ id: "u1", status: "ready", run_no: 2, title: "Schedule" }),
        card({ id: "u2", status: "todo", run_no: 2, title: "Email" }),
      ),
    );
    expect(runningHero.state).toBe("working");
    expect(runningHero.primary.label).not.toBe("Add inputs");
    expect(runningHero.headline).toBe("Run 2 · 38% · 1 of 4 steps done");
    expect(runningHero.why).toContain("Now: Build PDF");
    expect(runningHero.progress).toEqual({
      runNo: 2,
      done: 1,
      running: 1,
      total: 4,
      percent: 38,
      currentStep: "Build PDF",
      etaSeconds: null,
    });

    // Runnable project without inputs leads directly with Start, not Add inputs.
    const readyNoInputs = project({ status: "active", runs: [], links: {} });
    const readyHero = hero(readyNoInputs);
    expect(readyHero.state).toBe("ready");
    expect(readyHero.primary.intent).toEqual({ kind: "start_run" });

    // Unmet readiness without inputs leads with the combined first-run action, not Add inputs.
    const planningNoInputs = project({ status: "planning", runs: [], links: {} });
    expect(hero(planningNoInputs, board(), [UNMET("status")]).primary.intent).toEqual({
      kind: "first_run",
      rev: 3,
    });
  });

  it("(e) memory, reference and sample links all count as inputs", () => {
    for (const kind of ["memory", "reference", "sample"] as const) {
      const p = project({ runs: [run()], links: { [kind]: [link({ kind })] } });
      expect(hero(p).key).not.toBe("inputs");
    }
  });

  it("(f) the first unmet readiness item, by its tab", () => {
    const p = project({ runs: [run()] });
    const h = hero(p, board(), [UNMET("profile", { tab: "settings" }), UNMET("plan", { tab: "plan" })]);
    expect(h.key).toBe("readiness:profile");
    expect(h.primary.intent).toEqual({ kind: "navigate", tab: "settings" });
  });

  it("(f) a brand-new planning project with a drafted or active plan uses one Approve plan & start Run 1 button", () => {
    const draft = {
      rev: 1,
      project_id: "p1",
      body: "",
      steps: [{ key: "s1", title: "Step 1" }],
      active: 0,
      created_by: "agent",
      created_at: NOW,
      activated_at: null,
      note: null,
      base_rev: 0,
    };
    const withDraft = hero(
      project({ status: "planning", runs: [] }),
      board(),
      [UNMET("plan", { tab: "plan", hint: "Rev 1 is waiting for your approval." }), UNMET("status")],
      { active: null, revisions: [draft] },
    );
    expect(withDraft.primary.label).toBe("Approve plan & start Run 1");
    expect(withDraft.primary.pendingLabel).toBe("Starting Run 1…");
    expect(withDraft.primary.intent).toEqual({ kind: "first_run", rev: 1 });
    expect(withDraft.secondary?.label).toBe("Review the plan");

    const withActive = hero(project({ status: "planning", runs: [] }), board(), [UNMET("status")]);
    expect(withActive.primary.label).toBe("Approve plan & start Run 1");
    expect(withActive.primary.intent).toEqual({ kind: "first_run", rev: 3 });

    // A paused project that already ran still uses Activate (not first_run).
    const paused = hero(project({ status: "paused", runs: [run()] }), board(), [UNMET("status")]);
    expect(paused.primary.intent).toEqual({ kind: "activate" });
    expect(paused.primary.pendingLabel).toBe("Activating…");
  });

  it("(f) a plan revision waiting for approval says so", () => {
    const h = hero(project(), board(), [UNMET("plan", { tab: "plan", hint: "Rev 4 is waiting for your approval." })]);
    expect(h.headline).toBe("A plan revision is waiting for you");
    expect(h.primary.label).toBe("Review the plan");
  });

  it("(g) a healthy working run: progress %, steps done, current step, ETA and next checkpoint", () => {
    const p = project({ runs: [RUNNING] });
    const b = board(
      card({ id: "r", status: "running", title: "Draft MOU" }),
      card({ id: "d", status: "done", title: "Gather facts", started_at: NOW - 300, completed_at: NOW - 60 }),
    );
    const pb = playbook([
      { key: "a", title: "Draft" },
      { key: "b", title: "Review drafts", checkpoint: true },
    ]);
    const h = hero(p, b, [], pb);
    expect(h.state).toBe("working");
    expect(h.needsPerson).toBe(false);
    expect(h.headline).toBe("Run 2 · 75% · 1 of 2 steps done");
    expect(h.why).toContain("Now: Draft MOU");
    expect(h.why).toContain("about 4m left");
    expect(h.why).toContain("review at “Review drafts” (step 2 of 2)");
    expect(h.progress?.percent).toBe(75);
    expect(h.progress?.etaSeconds).toBe(240);
    expect(h.primary.intent).toEqual({ kind: "open_run", runNo: 2 });
  });

  it("(g) a live run with no cards does not count cards from an earlier run", () => {
    const p = project({ runs: [run({ run_no: 2, status: "running", started_at: NOW - 60, ended_at: null })] });
    const b = board(
      card({ id: "old1", status: "done", title: "Old step 1", run_no: 1 }),
      card({ id: "old2", status: "done", title: "Old step 2", run_no: 1 }),
    );
    const h = hero(p, b, [], playbook());
    expect(h.state).toBe("working");
    expect(h.headline).toBe("Run 2 is working · 0%");
    expect(h.progress?.total).toBe(0);
    expect(h.progress?.percent).toBe(0);
  });

  it("(h) idle after work: start the next run, or say what to change", () => {
    const p = project({ runs: [run({ run_no: 2 })] });
    const h = hero(p);
    expect(h.state).toBe("idle");
    expect(h.headline).toBe("Start the next iteration");
    expect(h.primary.label).toBe("Start run");
    expect(h.primary.intent).toEqual({ kind: "start_run" });
    expect(h.primary.effect).toBe("Starts run 3 with plan rev 3.");
    expect(h.secondary?.intent).toEqual({ kind: "change_request" });
  });

  it("(h) every output accepted on a one-off: offer Mark done", () => {
    const p = project({ runs: [run({ run_no: 2 })], outputs: [output({ status: "accepted" })] });
    const h = hero(p);
    expect(h.primary.intent).toEqual({ kind: "mark_done" });
    expect(h.secondary?.intent).toEqual({ kind: "start_run" });
  });

  it("(h) a repeatable project never offers Mark done", () => {
    const p = project({ cadence: "repeatable", runs: [run()], outputs: [output({ status: "accepted" })] });
    expect(hero(p).primary.intent).toEqual({ kind: "start_run" });
  });

  it("brand-new and ready: Start run", () => {
    const h = hero(project());
    expect(h.state).toBe("ready");
    expect(h.primary.label).toBe("Start run");
  });

  it("archived and done projects ask nothing", () => {
    expect(hero(project({ archived: true, runs: [run({ status: "waiting" })] })).state).toBe("archived");
    expect(hero(project({ status: "done", runs: [run()] })).state).toBe("done");
  });
});

describe("needsYouItems", () => {
  const p = project({
    runs: [run({ run_no: 3, status: "waiting", ended_at: null })],
    outputs: [output({ status: "delivered" })],
    links: {},
  });
  const b = board(AGENT_TRIAGE[0], card({ id: "b", status: "blocked" }));
  const items = needsYouItems({
    project: p,
    board: b,
    readiness: [UNMET("plan", { tab: "plan" })],
    playbook: PB,
    now: NOW,
  });

  it("lists every category (a)–(e), ranked without optional inputs", () => {
    expect(items.map((i) => i.group)).toEqual(["run", "triage", "blocked", "outputs", "readiness"]);
    const ranks = items.map((i) => NEEDS_YOU_ORDER.indexOf(i.group));
    expect([...ranks].sort((x, y) => x - y)).toEqual(ranks);
  });

  it("gives every item a one-tap action", () => {
    for (const item of items) {
      expect(item.action.label.length).toBeGreaterThan(0);
      expect(item.action.effect.length).toBeGreaterThan(0);
      if (isMutation(item.action.intent)) expect(item.action.pendingLabel).toBeTruthy();
    }
  });
});

describe("nextAction invariants", () => {
  const scenarios: [string, ProjectDetail, ProjectBoardView | null, ReadinessItem[]][] = [
    ["waiting", project({ runs: [run({ status: "waiting" })] }), board(), []],
    ["stalled-blocked", project({ runs: [RUNNING] }), board(card({ status: "blocked" })), []],
    ["stalled-old", project({ runs: [RUNNING] }), board(card({ status: "todo" })), []],
    ["stalled-triage", project({ runs: [RUNNING] }), board(...AGENT_TRIAGE), []],
    ["failed", project({ runs: [run({ status: "failed" })] }), board(), []],
    ["blocked-run", project({ runs: [run({ status: "blocked" })] }), board(), []],
    ["triage", project({ runs: [run()] }), board(...AGENT_TRIAGE), []],
    ["blocked", project({ runs: [run()] }), board(card({ status: "blocked" })), []],
    ["outputs", project({ outputs: [output({ status: "delivered" })] }), board(), []],
    ["inputs", project({ links: {} }), null, []],
    ["readiness", project(), board(), [UNMET("outputs", { tab: "outputs" })]],
    ["working", project({ runs: [RUNNING] }), board(card({ status: "running" })), []],
    ["idle", project({ runs: [run()] }), board(), []],
    ["new", project(), board(), []],
  ];

  it.each(scenarios)("%s: never 'nothing needed' while someone is needed", (_name, p, b, r) => {
    const items = needsYouItems({ project: p, board: b, readiness: r, playbook: PB, now: NOW });
    const h = nextAction(p, b, r, PB, NOW);
    expect(h).not.toBeNull();
    expect(h.headline.length).toBeGreaterThan(0);
    if (items.length > 0) {
      expect(h.needsPerson).toBe(true);
      expect(h.state).not.toBe("working");
      expect(items.some((i) => i.key === h.key)).toBe(true);
    }
  });

  it.each(scenarios.filter(([name]) => name.startsWith("stalled") || name === "failed" || name === "blocked-run"))(
    "%s: a stalled or failed run is never calm",
    (_name, p, b, r) => {
      const h = nextAction(p, b, r, PB, NOW);
      expect(h.tone).toBe("danger");
      expect(["stalled", "failed"]).toContain(h.state);
    },
  );
});

describe("stopped by you vs real failures", () => {
  const fourStepPlaybook: ProjectPlaybookResponse = {
    ...PB,
    active: {
      ...PB.active!,
      steps: [
        { key: "s1", title: "Step 1" },
        { key: "s2", title: "Step 2" },
        { key: "s3", title: "Step 3" },
        { key: "s4", title: "Step 4" },
      ],
    },
  };

  it("renders a user-stopped run as 'You stopped Run N · X of Y steps done' with Resume and Start over", () => {
    const p = project({
      runs: [run({ run_no: 1, status: "cancelled", stopped_by: "user-1" })],
    });
    const b = board(
      card({ id: "c1", run_no: 1, status: "done", title: "Step 1" }),
      card({ id: "c2", run_no: 1, status: "archived", title: "Step 2" }),
    );
    const h = nextAction(p, b, [], fourStepPlaybook, NOW);
    expect(h.state).toBe("stopped");
    expect(h.tone).toBe("info");
    expect(h.headline).toBe("You stopped Run 1 · 1 of 4 steps done");
    expect(h.why).toContain("step 2");
    expect(h.primary.label).toBe("Resume Run 1");
    expect(h.primary.intent).toEqual({ kind: "resume_run", runNo: 1 });
    expect(h.secondary?.label).toBe("Start over");
    expect(h.secondary?.intent).toEqual({ kind: "start_run" });
    expect(h.headline).not.toMatch(/blocked|error|failed/i);
  });

  it("filters legacy 'run stopped from agent-home' blocked cards so they never show as error blocks", () => {
    const p = project({
      runs: [run({ run_no: 1, status: "cancelled", stopped_by: null })],
    });
    const b = board(
      card({ id: "c1", run_no: 1, status: "done", title: "Step 1" }),
      card({
        id: "c2",
        run_no: 1,
        status: "blocked",
        title: "Step 2",
        block_reason: "run stopped from agent-home",
      }),
    );
    const items = needsYouItems({
      project: p,
      board: b,
      readiness: [],
      playbook: fourStepPlaybook,
      now: NOW,
    });
    expect(items.some((i) => i.group === "blocked")).toBe(false);
    const h = nextAction(p, b, [], fourStepPlaybook, NOW);
    expect(h.state).toBe("stopped");
    expect(h.headline).toBe("You stopped Run 1 · 1 of 4 steps done");
  });

  it("keeps error / Retry wording for real failures and real error blocks", () => {
    const pFailed = project({
      cadence: "one_off",
      runs: [run({ run_no: 2, status: "failed", outcome: "HTTP 500" })],
    });
    const hFailed = nextAction(pFailed, board(), [], fourStepPlaybook, NOW);
    expect(hFailed.state).toBe("failed");
    expect(hFailed.tone).toBe("danger");
    expect(hFailed.primary.label).toBe("Retry");

    const pBlocked = project({ runs: [run({ run_no: 2, status: "done" })] });
    const bBlocked = board(
      card({
        id: "c9",
        run_no: 2,
        status: "blocked",
        title: "Fetch RSS",
        block_reason: "HTTP 500 from upstream",
      }),
    );
    const hBlocked = nextAction(pBlocked, bBlocked, [], fourStepPlaybook, NOW);
    expect(hBlocked.headline).toContain("is blocked");
    expect(hBlocked.why).toContain("It stopped on an error");
    expect(hBlocked.primary.label).toBe("Retry");
  });
});
