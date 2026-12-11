// Agent Registry: agent roles and the AI / GitHub providers they use.
import { get, post, put, del } from "../api.js";
import { h, clear, field, usd, when, act, table, lamp, add, fill } from "../dom.js";
import { go, refreshStrip } from "../app.js";
import { heading } from "./shared.js";

const URL_HINT = {
  openai: "Leave empty for https://api.openai.com/v1.",
  anthropic: "Leave empty for https://api.anthropic.com/v1.",
  gemini: "Leave empty for https://generativelanguage.googleapis.com/v1beta.",
  ollama: "Private address only, reached over Tailscale or WireGuard, for example http://100.64.0.10:11434. Public addresses are refused.",
  comfyui: "Private address only, for example http://100.64.0.10:8188. Public addresses are refused.",
  github: "Leave empty for https://api.github.com.",
};
const SECRET_HINT = {
  openai: "Project API key. Set a monthly spend limit on the OpenAI side as well.",
  anthropic: "Console API key from a workspace with a spend limit.",
  gemini: "API key from Google AI Studio, restricted to the Generative Language API.",
  ollama: "Optional bearer token if your private proxy requires one.",
  comfyui: "Optional bearer token if your private proxy requires one.",
  github: "Fine-grained token limited to the listed repositories: Actions read and write, Contents read, Metadata read, plus Pull requests, Checks and Commit statuses read for the PR view.",
};

export async function render(view, args) {
  const tab = args[0] === "providers" ? "providers" : "agents";
  const tabs = h("div", { class: "tabs", role: "tablist" },
    h("button", { role: "tab", "aria-selected": String(tab === "agents"), onclick: () => go("#/agents") }, "Agent roles"),
    h("button", { role: "tab", "aria-selected": String(tab === "providers"), onclick: () => go("#/agents/providers") }, "Providers and keys"));
  add(view, heading("Agent Registry", "Agents are roles in the production line. Each role uses one provider and model. Keys are encrypted on the server and never sent back to the browser."), tabs);
  const body = h("div", {});
  add(view, body);
  if (tab === "providers") await renderProviders(body);
  else await renderAgents(body);
}

// --- agent roles -------------------------------------------------------------------------------------
async function renderAgents(body) {
  const [agents, prov] = await Promise.all([get("/api/agents"), get("/api/providers")]);
  const chatProviders = prov.providers.filter((p) => prov.kinds[p.kind]?.chat);
  if (!chatProviders.length) {
    add(body, h("div", { class: "notice wait" }, h("p", {}, "No language-model provider is configured yet. Add one under Providers and keys, run its connection test, then assign it here."),
      h("p", {}, h("button", { class: "primary", onclick: () => go("#/agents/providers") }, "Add a provider"))));
  }
  const editor = h("div", {});
  add(body, table([
    { label: "Role", render: (a) => h("span", {}, h("b", {}, a.name), h("br"), h("span", { class: "small muted" }, a.responsibility)) },
    { label: "Provider", render: (a) => a.provider_name || h("span", { class: "status" }, lamp("idle"), "not assigned") },
    { label: "Model", render: (a) => a.effective_model ? h("span", { class: "mono" }, a.effective_model) : "–" },
    { label: "Used by", render: (a) => a.used_by_stages.join(", ") || "–" },
    { label: "State", render: (a) => a.enabled ? "on" : "off" },
  ], agents, (a) => openAgent(a)), editor);

  function openAgent(a) {
    const provider = h("select", {}, h("option", { value: "" }, "Not assigned"),
      chatProviders.map((p) => h("option", { value: p.id, selected: p.id === a.provider_id }, `${p.name} (${p.kind_label})`)));
    const modelList = h("datalist", { id: `models-${a.key}` });
    const model = h("input", { type: "text", value: a.model, list: modelList.id, placeholder: "Uses the provider default model when empty" });
    const fillModels = () => {
      const p = chatProviders.find((x) => String(x.id) === provider.value);
      fill(modelList, (p?.models || []).map((m) => h("option", { value: m })));
    };
    provider.addEventListener("change", fillModels);
    fillModels();
    const maxTok = h("input", { type: "number", min: 256, max: 64000, step: 256, value: a.max_output_tokens });
    const temp = h("input", { type: "number", min: 0, max: 2, step: 0.1, value: a.temperature ?? "", placeholder: "Provider default" });
    const prompt = h("textarea", { rows: 8, class: "code" }, a.system_prompt);
    const enabled = h("input", { type: "checkbox", checked: a.enabled });
    const save = h("button", { class: "primary", type: "submit" }, "Save role");
    fill(editor, h("form", { class: "plate", onsubmit: (e) => { e.preventDefault(); act(save, async () => {
      await put(`/api/agents/${a.key}`, { provider_id: provider.value ? Number(provider.value) : null, model: model.value,
        max_output_tokens: Number(maxTok.value), temperature: temp.value === "" ? null : Number(temp.value), system_prompt: prompt.value, enabled: enabled.checked });
      go("#/agents");
    }, "Role saved."); } },
    h("h2", {}, a.name), h("p", { class: "muted" }, a.responsibility),
    h("div", { class: "grid two" }, field("Provider", provider), field("Model", model, "Pick from the models the connection test returned, or type an exact model name."), modelList,
      field("Maximum output tokens", maxTok), field("Temperature", temp, "Leave empty for the provider default. Some reasoning models reject it.")),
    field("System prompt", prompt, "The stage adds the required JSON shape and the project context after this prompt."),
    h("label", { class: "check" }, enabled, " Role is on"),
    h("div", { class: "actions" }, save, h("button", { type: "button", class: "quiet", onclick: () => clear(editor) }, "Close"))));
    editor.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

// --- providers --------------------------------------------------------------------------------------------
async function renderProviders(body) {
  const data = await get("/api/providers");
  const editor = h("div", {});
  const addKind = h("select", {}, Object.entries(data.kinds).map(([k, v]) => h("option", { value: k }, v.label)));
  const listBox = h("div", {});
  const paintList = () => fill(listBox, table([
      { label: "Provider", render: (p) => h("span", {}, h("b", {}, p.name), h("br"), h("span", { class: "small muted" }, p.kind_label)) },
      { label: "Key", render: (p) => p.has_secret ? h("span", { class: "mono" }, p.secret_hint) : "none" },
      { label: "Connection", render: (p) => p.last_test_at ? h("span", { class: "status", title: p.last_test_message }, lamp(p.last_test_ok ? "succeeded" : "failed"), `${p.last_test_ok ? "OK" : "Failed"} ${when(p.last_test_at)}`) : h("span", { class: "status" }, lamp("idle"), "not tested") },
      { label: "This month", num: true, render: (p) => `${usd(p.month_spend_usd)}${p.monthly_budget_usd ? ` / ${usd(p.monthly_budget_usd, 2)}` : ""}` },
      { label: "State", render: (p) => p.enabled ? "on" : "off" },
    ], data.providers, (p) => openProvider(p)) || h("p", { class: "empty" }, "No providers yet. Add the first one below."));
  paintList();
  add(body, 
    h("div", { class: "notice" }, h("p", {}, "Cloud providers are called from the server only. Ollama and ComfyUI must sit on a private network address (Tailscale or WireGuard to your workstation) and are never exposed publicly."),
      h("p", {}, "Paid models run only after you enter their price per million tokens. Without a price the agent refuses to call the model, so spend is always counted.")),
    listBox,
    h("div", { class: "row" }, field("Add a provider", addKind), h("button", { class: "primary", onclick: () => openProvider({ kind: addKind.value }) }, "Add")),
    editor);

  function openProvider(p) {
    const isNew = !p.id;
    const kind = data.kinds[p.kind];
    const name = h("input", { type: "text", value: p.name || kind.label.split(" (")[0], maxlength: 64 });
    const url = h("input", { type: "url", value: p.base_url || "", placeholder: kind.private_only ? "http://100.x.y.z:port" : "Default endpoint" });
    const secret = h("input", { type: "password", autocomplete: "off", spellcheck: "false", placeholder: p.has_secret ? `Stored (${p.secret_hint}). Leave empty to keep it.` : "Paste the key" });
    const model = h("input", { type: "text", value: p.default_model || "", list: "prov-models" });
    const models = h("datalist", { id: "prov-models" }, (p.models || []).map((m) => h("option", { value: m })));
    const budget = h("input", { type: "number", min: 0, step: 1, value: p.monthly_budget_usd ?? 0 });
    const enabled = h("input", { type: "checkbox", checked: p.enabled ?? true });
    const repos = p.kind === "github" ? h("textarea", { rows: 3, placeholder: "owner/repository, one per line" }, (p.settings?.allowed_repos || []).join("\n")) : null;
    const workflow = p.kind === "comfyui" ? h("textarea", { rows: 6, class: "code", placeholder: p.settings?.workflow ? `Workflow ${p.settings.workflow}. Paste a new one to replace it.` : "Paste an API-format workflow JSON containing {{prompt}} (and optionally {{seed}})" }) : null;
    const save = h("button", { class: "primary", type: "submit" }, isNew ? "Save provider" : "Save changes");
    const payload = () => ({ kind: p.kind, name: name.value, base_url: url.value.trim(), secret: secret.value || null, default_model: model.value,
      monthly_budget_usd: Number(budget.value || 0), enabled: enabled.checked,
      allowed_repos: repos ? repos.value.split(/\s+/).filter(Boolean) : null, workflow_json: workflow && workflow.value.trim() ? workflow.value : null });

    const form = h("form", { class: "plate", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); act(save, async () => {
      const out = isNew ? await post("/api/providers", payload()) : await put(`/api/providers/${p.id}`, payload());
      secret.value = "";
      refreshStrip();
      openProvider(out);
      refreshList();
    }, "Provider saved. Run the connection test next."); } },
    h("h2", {}, isNew ? `New ${kind.label}` : p.name),
    h("div", { class: "grid two" },
      field("Name", name),
      field("Endpoint", url, URL_HINT[p.kind]),
      kind.needs_secret || p.kind === "ollama" || p.kind === "comfyui" ? field(kind.needs_secret ? "API key or token" : "Bearer token (optional)", secret, SECRET_HINT[p.kind]) : null,
      kind.chat ? [field("Default model", model, "Run the connection test to load the model list."), models] : null,
      p.kind !== "github" ? field("Monthly limit (USD)", budget, "0 means no provider limit; the global and job limits still apply.") : null),
    repos ? field("Allowed repositories", repos, "The platform refuses any repository not on this list.") : null,
    workflow ? field("Image workflow", workflow) : null,
    h("label", { class: "check" }, enabled, " Provider is on"),
    h("div", { class: "actions" }, save,
      !isNew ? h("button", { type: "button", onclick: (e) => act(e.currentTarget, async () => {
        const out = await post(`/api/providers/${p.id}/test`);
        openProvider(out); refreshList(); refreshStrip();
        if (!out.last_test_ok) throw new Error(`Connection test failed: ${out.last_test_message}`);
      }, "Connection test passed.") }, "Test connection") : null,
      !isNew ? h("button", { type: "button", class: "danger", onclick: (e) => { if (confirm(`Delete ${p.name}? Its encrypted key is removed.`)) act(e.currentTarget, async () => { await del(`/api/providers/${p.id}`); go("#/agents/providers"); }, "Provider deleted."); } }, "Delete") : null,
      h("button", { type: "button", class: "quiet", onclick: () => clear(editor) }, "Close")));

    const parts = [form];
    if (!isNew && p.last_test_at) {
      parts.push(h("div", { class: `notice ${p.last_test_ok ? "ok" : "fault"}` }, h("p", {}, h("b", {}, p.last_test_ok ? "Last test passed " : "Last test failed "), when(p.last_test_at)), h("p", { class: "small" }, p.last_test_message)));
    }
    if (!isNew && kind.chat && !["ollama"].includes(p.kind)) parts.push(pricePlate(p));
    fill(editor, parts);
    editor.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function pricePlate(p) {
    const model = h("input", { type: "text", list: "prov-models", value: p.default_model || "" });
    const inp = h("input", { type: "number", min: 0, step: "0.01" });
    const out = h("input", { type: "number", min: 0, step: "0.01" });
    const save = h("button", { class: "primary", type: "submit" }, "Save price");
    return h("form", { class: "plate", onsubmit: (e) => { e.preventDefault(); act(save, async () => {
      const res = await put(`/api/providers/${p.id}/prices`, { model: model.value.trim(), input_per_mtok_usd: Number(inp.value), output_per_mtok_usd: Number(out.value) });
      openProvider(res);
    }, "Price saved."); } },
    h("h3", {}, "Model prices"),
    h("p", { class: "small muted" }, "Copy the current list price from the provider's pricing page. Costs are estimated from the token counts the provider reports."),
    table([
      { label: "Model", render: (r) => h("span", { class: "mono" }, r.model) },
      { label: "Input per 1M tokens", num: true, render: (r) => usd(r.input_per_mtok_usd, 2) },
      { label: "Output per 1M tokens", num: true, render: (r) => usd(r.output_per_mtok_usd, 2) },
      { label: "", render: (r) => h("button", { type: "button", class: "quiet small", onclick: (e) => act(e.currentTarget, async () => {
        openProvider(await del(`/api/providers/${p.id}/prices/${encodeURIComponent(r.model)}`)); }, "Price removed.") }, "Remove") },
    ], p.prices) || h("p", { class: "empty" }, "No prices yet. Calls to paid models are refused until a price exists."),
    h("div", { class: "grid three" }, field("Model", model), field("Input USD per 1M", inp), field("Output USD per 1M", out)),
    h("div", { class: "actions" }, save));
  }

  async function refreshList() {
    const fresh = await get("/api/providers").catch(() => null);
    if (!fresh) return;
    data.providers = fresh.providers;
    paintList();
  }
}

