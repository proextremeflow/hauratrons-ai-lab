// Testing Center: every execution in the isolated runner, with its real output.
import { get } from "../api.js";
import { h, clear, when, table, status, pre, add, fill } from "../dom.js";
import { heading } from "./shared.js";

const PROFILE_LABEL = { "python-test": "Automated tests", "python-build": "Build", "selftest-network": "Isolation self-test" };

export async function render(view, args) {
  const rows = await get("/api/executions?limit=100");
  const detail = h("div", {});
  const passed = rows.filter((r) => r.status === "passed").length;

  add(view, 
    heading("Testing Center", "Code written by agents runs only in the isolated runner: no network, no Docker socket, read-only system, an unprivileged user and hard time, memory and process limits."),
    h("div", { class: "readouts" },
      h("div", { class: "readout" }, h("div", { class: "v" }, String(rows.length)), h("div", { class: "k" }, "Recent executions")),
      h("div", { class: "readout" }, h("div", { class: "v" }, String(passed)), h("div", { class: "k" }, "Passed")),
      h("div", { class: "readout" }, h("div", { class: "v" }, String(rows.length - passed)), h("div", { class: "k" }, "Failed, timed out or errored"))),
    table([
      { label: "Run", render: (r) => h("span", { class: "mono" }, r.exec_uid.slice(0, 8)) },
      { label: "Kind", render: (r) => PROFILE_LABEL[r.profile] || r.profile },
      { label: "Job", render: (r) => r.job_id ? h("a", { href: `#/jobs/${r.job_id}`, onclick: (e) => e.stopPropagation() }, `#${r.job_id}`) : "–" },
      { label: "Result", render: (r) => status(r.status) },
      { label: "Tests", render: (r) => r.summary?.summary ? `${r.summary.summary.tests ?? 0} run, ${r.summary.summary.failures ?? 0} failed` : "–" },
      { label: "Duration", num: true, render: (r) => r.duration_ms ? `${(r.duration_ms / 1000).toFixed(1)} s` : "–" },
      { label: "Started", render: (r) => when(r.created_at) },
    ], rows, (r) => open(r.id)) || h("p", { class: "empty" }, "No executions yet. They appear when a job reaches its test or build stage, or when the runner self-test is run from the server."),
    detail);

  async function open(id) {
    const e = await get(`/api/executions/${id}`);
    const cases = e.summary?.summary?.cases || [];
    fill(detail, h("div", { class: "plate" },
      h("div", { class: "page-head" }, h("h2", {}, `${PROFILE_LABEL[e.profile] || e.profile}, run ${e.exec_uid.slice(0, 8)}`),
        h("button", { class: "quiet", onclick: () => clear(detail) }, "Close")),
      h("dl", { class: "kv" },
        h("dt", {}, "Result"), h("dd", {}, status(e.status)),
        h("dt", {}, "Exit code"), h("dd", {}, e.exit_code ?? "–"),
        h("dt", {}, "Duration"), h("dd", {}, e.duration_ms ? `${e.duration_ms} ms` : "–"),
        e.summary?.limits ? [h("dt", {}, "Limits"), h("dd", { class: "mono small" }, Object.entries(e.summary.limits).map(([k, v]) => `${k}=${v}`).join("  "))] : null,
        h("dt", {}, "Finished"), h("dd", {}, when(e.finished_at))),
      cases.length ? [h("h3", {}, "Test cases"), table([
        { label: "Case", render: (c) => h("span", { class: "mono" }, c.name) },
        { label: "Outcome", render: (c) => status(c.outcome === "passed" ? "succeeded" : c.outcome === "skipped" ? "skipped" : "failed") },
      ], cases)] : null,
      h("h3", {}, "Standard output"), pre(e.stdout || "(empty)"),
      e.stderr ? [h("h3", {}, "Standard error"), pre(e.stderr)] : null));
    detail.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  if (args[0]) open(Number(args[0]));
}
