// Components shared by several sections.
import { post } from "../api.js";
import { h, clear, status, when, usd, act, table, lamp, add } from "../dom.js";
import { go, refreshStrip } from "../app.js";

const KIND_LABEL = {
  stage_gate: "Stage approval", budget: "Budget limit", runner: "Runner not ready", github_dispatch: "GitHub workflow run",
};

export function approvalCard(a, onDone) {
  const note = h("textarea", { rows: 2, placeholder: a.kind === "stage_gate" ? "Feedback for the agent if you reject (optional)" : "Note (optional)" });
  const needsConfirm = a.kind === "github_dispatch" && a.payload?.protected;
  const confirm = needsConfirm ? h("input", { type: "text", placeholder: `Type ${a.payload.workflow_name} to approve` }) : null;
  const decide = (decision, btn) => act(btn, async () => {
    await post(`/api/approvals/${a.id}/${decision}`, { note: note.value, confirm_text: confirm ? confirm.value : "" });
    refreshStrip();
    onDone?.();
  }, decision === "approve" ? "Approved." : "Rejected.");
  const approveLabel = a.kind === "budget" || a.kind === "runner" ? "Resume job" : a.kind === "github_dispatch" ? "Approve and run" : "Approve";
  const approveBtn = h("button", { class: "primary", onclick: (e) => decide("approve", e.currentTarget) }, approveLabel);
  const rejectBtn = h("button", { onclick: (e) => decide("reject", e.currentTarget) }, a.kind === "stage_gate" ? "Reject with feedback" : "Reject");
  return h("div", { class: "notice wait" },
    h("p", {}, h("b", {}, KIND_LABEL[a.kind] || a.kind)), h("p", {}, a.title),
    a.detail ? h("p", { class: "small" }, a.detail) : null,
    a.kind === "budget" ? h("p", { class: "small muted" }, "Raise the job budget on the job page (or the provider or global limit in Finance), then resume.") : null,
    a.status === "pending" ? h("div", {}, note, confirm,
      h("div", { class: "actions" }, approveBtn, rejectBtn,
        a.job_id ? h("button", { class: "quiet", onclick: () => go(`#/jobs/${a.job_id}`) }, `Open job #${a.job_id}`) : null))
      : h("p", { class: "small" }, `${a.status} by ${a.decided_by} ${when(a.decided_at)}${a.note ? ` – ${a.note}` : ""}`));
}

export function approvalsList(container, approvals, onDone, emptyText = "Nothing is waiting for your approval.") {
  clear(container);
  const pending = approvals.filter((a) => a.status === "pending");
  if (!pending.length) add(container, h("p", { class: "empty" }, emptyText));
  pending.forEach((a) => add(container, approvalCard(a, onDone)));
}

export function jobsTable(jobs) {
  return table([
    { label: "Job", render: (j) => h("span", {}, h("b", {}, `#${j.id} `), j.title) },
    { label: "Project", key: "project" },
    { label: "Status", render: (j) => status(j.status) },
    { label: "Stages", render: (j) => `${j.progress.done}/${j.progress.total}` },
    { label: "Spend", num: true, render: (j) => `${usd(j.spent_usd)} / ${usd(j.budget_usd, 2)}` },
    { label: "Created", render: (j) => when(j.created_at) },
  ], jobs, (j) => go(`#/jobs/${j.id}`));
}

export function heading(title, lede, ...right) {
  return h("div", {}, h("div", { class: "page-head" }, h("h1", {}, title), right.length ? h("div", { class: "actions" }, right) : null),
    lede ? h("p", { class: "lede" }, lede) : null);
}

export { lamp };
