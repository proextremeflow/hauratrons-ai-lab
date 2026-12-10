// Command Center: issue a product directive, act on approvals, watch recent jobs.
import { get, post } from "../api.js";
import { h, field, usd, act, add } from "../dom.js";
import { go, refreshStrip } from "../app.js";
import { approvalsList, jobsTable, heading } from "./shared.js";

export async function render(view) {
  const [ov, projects, approvals, status] = await Promise.all([
    get("/api/overview"), get("/api/projects"), get("/api/approvals?status=pending"), get("/api/system/status"),
  ]);
  const active = (ov.jobs_by_status.running || 0) + (ov.jobs_by_status.queued || 0) + (ov.jobs_by_status.awaiting_approval || 0);

  const approvalsBox = h("div", {});
  const reload = async () => approvalsList(approvalsBox, await get("/api/approvals?status=pending"), reload);
  approvalsList(approvalsBox, approvals, reload);

  // --- directive form
  const project = h("select", {}, projects.map((p) => h("option", { value: p.id }, `${p.name} (${p.pipeline} pipeline)`)));
  const title = h("input", { type: "text", maxlength: 200, placeholder: "Short name for this job" });
  const directive = h("textarea", { class: "directive", maxlength: 20000,
    placeholder: "Describe the product: who it is for, what it must do, constraints, and what done looks like." });
  const budget = h("input", { type: "number", min: "0.05", max: "1000", step: "0.05", value: "2.00" });
  const attempts = h("input", { type: "number", min: "1", max: "6", value: "3" });
  const cycles = h("input", { type: "number", min: "0", max: "5", value: "2" });
  const gate = h("input", { type: "checkbox", checked: true });
  const pipelineNote = h("p", { class: "hint" });
  const updateNote = () => {
    const p = projects.find((x) => String(x.id) === project.value);
    pipelineNote.textContent = p?.pipeline === "software"
      ? "Software pipeline: requirements through architecture, code, independent review, tests in the isolated runner, build and a release candidate."
      : "Planning pipeline: requirements, market analysis, creative direction, architecture, assets and a planning report. Builds for this project run in Release Center.";
  };
  project.addEventListener("change", updateNote);
  updateNote();
  const configured = status.providers.some((p) => p.enabled && p.last_test_ok && p.kind !== "github" && p.kind !== "comfyui");
  const submit = h("button", { class: "primary", type: "submit" }, "Start production job");
  const form = h("form", { class: "plate", onsubmit: (e) => {
    e.preventDefault();
    act(submit, async () => {
      const job = await post("/api/jobs", {
        project_id: Number(project.value), title: title.value, directive: directive.value, budget_usd: Number(budget.value),
        max_task_attempts: Number(attempts.value), max_fix_cycles: Number(cycles.value), architecture_gate: gate.checked,
      });
      refreshStrip();
      go(`#/jobs/${job.id}`);
    }, "Job created.");
  } },
    h("h2", {}, "New product directive"),
    configured ? null : h("div", { class: "notice wait" }, h("p", {}, "No language-model provider has passed a connection test yet. ",
      h("a", { href: "#/agents" }, "Add a provider and assign agents"), " before starting a job, or the first stage will fail with a clear message.")),
    field("Project", project), pipelineNote,
    field("Title", title),
    field("Directive", directive, "One comprehensive prompt. The agents turn it into requirements, open questions and a plan."),
    h("div", { class: "row" },
      field("Budget for this job (USD)", budget, "Model calls stop at this limit until you raise it."),
      field("Attempts per stage", attempts),
      field("Fix cycles", cycles, "Review or test failures send code back this many times.")),
    h("label", { class: "check" }, gate, "Ask me to approve the architecture before any code is written"),
    h("div", { class: "actions" }, submit));

  add(view, 
    heading("Command Center", "Describe a product once. The pipeline plans, builds and tests it; you approve the decisions that matter."),
    h("div", { class: "readouts" },
      h("div", { class: "readout" }, h("div", { class: "v" }, active), h("div", { class: "k" }, "Active jobs")),
      h("div", { class: "readout" }, h("div", { class: "v" }, ov.pending_approvals), h("div", { class: "k" }, "Waiting for you")),
      h("div", { class: "readout" }, h("div", { class: "v" }, ov.jobs_by_status.completed || 0), h("div", { class: "k" }, "Completed jobs")),
      h("div", { class: "readout" }, h("div", { class: "v" }, usd(ov.month_spend_usd, 2)), h("div", { class: "k" }, "Model spend this month"))),
    h("div", { class: "split" },
      h("div", {}, form),
      h("div", {}, h("h2", {}, "Waiting for you"), approvalsBox)),
    h("h2", {}, "Recent jobs"),
    jobsTable(ov.recent_jobs) || h("p", { class: "empty" }, "No jobs yet. Start one with a directive above."));
}
