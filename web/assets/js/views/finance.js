// Finance: spend this month against the global, provider and job limits.
import { get, put } from "../api.js";
import { h, field, usd, act, table, status, meter, add } from "../dom.js";
import { go, refreshStrip } from "../app.js";
import { heading } from "./shared.js";

export async function render(view) {
  const f = await get("/api/finance/summary");
  const limit = h("input", { type: "number", min: 0, step: 1, value: f.global_monthly_budget_usd });
  const save = h("button", { class: "primary", type: "submit" }, "Save limit");
  const blocked = f.global_monthly_budget_usd <= 0;

  add(view, 
    heading("Finance", "Every model call is priced from the provider's reported token counts and the prices you entered. Calls are checked against three limits before they are sent: the job budget, the provider's monthly limit and the global monthly limit."),
    blocked ? h("div", { class: "notice fault" }, h("p", {}, "The global monthly limit is 0, so no paid model call can run. Set a limit below to allow spending. Local Ollama and ComfyUI are free and not blocked.")) : null,
    h("div", { class: "readouts" },
      h("div", { class: "readout" }, h("div", { class: "v" }, usd(f.month_spend_usd)), h("div", { class: "k" }, `spent since ${f.month_start.slice(0, 10)}`),
        meter(f.month_spend_usd, f.global_monthly_budget_usd)),
      h("div", { class: "readout" }, h("div", { class: "v" }, usd(f.global_monthly_budget_usd, 2)), h("div", { class: "k" }, "Global monthly limit")),
      h("div", { class: "readout" }, h("div", { class: "v" }, String(f.failed_calls)), h("div", { class: "k" }, "Failed calls this month"))),
    h("form", { class: "plate row", onsubmit: (e) => { e.preventDefault(); act(save, async () => {
      await put("/api/finance/settings", { global_monthly_budget_usd: Number(limit.value || 0) }); refreshStrip(); go("#/finance");
    }, "Limit saved."); } },
    field("Global monthly limit (USD)", limit, "Applies to all paid providers together. Your proposed plan was about 500 zł a month; set the USD equivalent you approve."), save),

    h("h2", {}, "Provider limits"),
    table([
      { label: "Provider", render: (b) => h("b", {}, b.provider) },
      { label: "Spent", num: true, render: (b) => usd(b.month_spend_usd) },
      { label: "Limit", num: true, render: (b) => b.monthly_budget_usd ? usd(b.monthly_budget_usd, 2) : "none" },
      { label: "", render: (b) => b.monthly_budget_usd ? meter(b.month_spend_usd, b.monthly_budget_usd) : "" },
    ], f.budgets, () => go("#/agents/providers")) || h("p", { class: "empty" }, "No providers yet."),

    h("h2", {}, "Spend by model this month"),
    table([
      { label: "Provider", key: "provider" },
      { label: "Model", render: (r) => h("span", { class: "mono" }, r.model) },
      { label: "Calls", num: true, key: "calls" },
      { label: "Cost", num: true, render: (r) => usd(r.cost_usd) },
    ], f.by_model) || h("p", { class: "empty" }, "No model calls this month."),

    h("h2", {}, "Jobs by spend"),
    table([
      { label: "Job", render: (j) => `#${j.id} ${j.title}` },
      { label: "Status", render: (j) => status(j.status) },
      { label: "Spent", num: true, render: (j) => `${usd(j.spent_usd)} of ${usd(j.budget_usd, 2)}` },
      { label: "", render: (j) => meter(j.spent_usd, j.budget_usd) },
    ], f.jobs, (j) => go(`#/jobs/${j.id}`)) || h("p", { class: "empty" }, "No job has spent anything yet."),

    h("h2", {}, "Daily spend, last 30 days"),
    table([
      { label: "Day", key: "day" },
      { label: "Cost", num: true, render: (d) => usd(d.cost_usd) },
    ], f.daily) || h("p", { class: "empty" }, "No spend in the last 30 days."),
    h("p", { class: "small muted" }, "Figures are estimates from token counts. The provider's own billing page is authoritative; set hard spend limits there as well."));
}
