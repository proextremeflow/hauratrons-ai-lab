// Projects and the job view (mimic board of stages, live log, approvals, artifacts).
import { get, post } from "../api.js";
import { h, clear, field, usd, when, clock, act, table, status, statusWord, lamp, meter, bytes, pre, toast, add, fill } from "../dom.js";
import { go, onLeave, refreshStrip } from "../app.js";
import { approvalsList, jobsTable, heading } from "./shared.js";

export async function render(view, args) {
  if (args[0] === "job" && args[1]) return renderJob(view, Number(args[1]));
  if (args[0]) return renderProject(view, Number(args[0]));
  return renderList(view);
}

// --- project list ----------------------------------------------------------------------------
async function renderList(view) {
  const [projects, jobs] = await Promise.all([get("/api/projects"), get("/api/jobs?limit=50")]);
  const name = h("input", { type: "text", maxlength: 128 });
  const slug = h("input", { type: "text", maxlength: 63, placeholder: "lowercase-with-dashes" });
  const kind = h("select", {}, h("option", { value: "python" }, "Python (full software pipeline)"),
    h("option", { value: "android_capacitor" }, "Android / Capacitor (planning pipeline, builds in GitHub Actions)"),
    h("option", { value: "generic" }, "Other (planning pipeline)"));
  const repo = h("input", { type: "text", placeholder: "owner/repository (optional)" });
  const desc = h("textarea", { rows: 3 });
  name.addEventListener("input", () => { if (!slug.dataset.touched) slug.value = name.value.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 62); });
  slug.addEventListener("input", () => { slug.dataset.touched = "1"; });
  const save = h("button", { class: "primary", type: "submit" }, "Create project");
  const form = h("form", { class: "plate", onsubmit: (e) => { e.preventDefault(); act(save, async () => {
    await post("/api/projects", { name: name.value, slug: slug.value, kind: kind.value, github_repo: repo.value, description: desc.value });
    go("#/projects");
  }, "Project created."); } },
  h("h2", {}, "New project"), field("Name", name), field("Slug", slug), field("Type", kind), field("GitHub repository", repo),
  field("Description", desc), h("div", { class: "actions" }, save));

  add(view, 
    heading("Projects", "Each project has a pipeline. Python projects run end to end in the isolated runner; Android projects are planned here and built in GitHub Actions."),
    table([
      { label: "Project", render: (p) => h("b", {}, p.name) },
      { label: "Type", render: (p) => p.kind.replace("_", " ") },
      { label: "Pipeline", key: "pipeline" },
      { label: "Repository", render: (p) => p.github_repo || "–" },
      { label: "Jobs", num: true, key: "jobs" },
    ], projects, (p) => go(`#/projects/${p.id}`)),
    h("h2", {}, "All jobs"),
    jobsTable(jobs) || h("p", { class: "empty" }, "No jobs yet. Start one in Command Center."),
    h("div", { class: "split" }, form, h("div", {})));
}

async function renderProject(view, id) {
  const [projects, jobs] = await Promise.all([get("/api/projects"), get(`/api/jobs?project_id=${id}`)]);
  const p = projects.find((x) => x.id === id);
  if (!p) throw new Error("Project not found.");
  add(view, 
    heading(p.name, p.description, h("button", { onclick: () => go("#/projects") }, "All projects")),
    h("dl", { class: "kv plate" }, h("dt", {}, "Type"), h("dd", {}, p.kind), h("dt", {}, "Pipeline"), h("dd", {}, p.pipeline),
      h("dt", {}, "Repository"), h("dd", {}, p.github_repo || "–"), h("dt", {}, "Default branch"), h("dd", {}, p.default_branch)),
    p.github_repo ? h("p", {}, h("a", { href: "#/releases" }, "Builds and APKs for this repository are in Release Center.")) : null,
    h("h2", {}, "Jobs"), jobsTable(jobs) || h("p", { class: "empty" }, "No jobs for this project yet."));
}

const SVG_NS = "http://www.w3.org/2000/svg";

// --- job view ------------------------------------------------------------------------------------
function depthMap(tasks) {
  const byKey = Object.fromEntries(tasks.map((t) => [t.key, t]));
  const memo = {};
  const depth = (k) => {
    if (memo[k] !== undefined) return memo[k];
    const deps = (byKey[k]?.depends_on || []).filter((d) => byKey[d]);
    memo[k] = deps.length ? Math.max(...deps.map(depth)) + 1 : 0;
    return memo[k];
  };
  tasks.forEach((t) => depth(t.key));
  return memo;
}

function drawWires(canvas, tasks) {
  const svg = canvas.querySelector("svg.wires");
  const grid = canvas.querySelector(".mimic-grid");
  if (!svg || !grid || getComputedStyle(svg).display === "none") return;
  const box = canvas.getBoundingClientRect();
  svg.setAttribute("viewBox", `0 0 ${box.width} ${box.height}`);
  while (svg.firstChild) svg.removeChild(svg.firstChild);
  const byKey = Object.fromEntries(tasks.map((t) => [t.key, t]));
  for (const t of tasks) {
    const to = grid.querySelector(`[data-key="${t.key}"]`);
    for (const d of t.depends_on) {
      const from = grid.querySelector(`[data-key="${d}"]`);
      if (!from || !to) continue;
      const a = from.getBoundingClientRect();
      const b = to.getBoundingClientRect();
      const x1 = a.right - box.left, y1 = a.top + a.height / 2 - box.top;
      const x2 = b.left - box.left, y2 = b.top + b.height / 2 - box.top;
      const mx = x2 - 12;
      const path = document.createElementNS(SVG_NS, "path");
      path.setAttribute("d", `M${x1},${y1} H${mx} V${y2} H${x2}`);
      if (["succeeded", "skipped"].includes(byKey[d].status)) path.setAttribute("class", "live");
      add(svg, path);
    }
  }
}

const artifactLink = (id, name) => id ? h("a", { href: `/api/artifacts/${id}/download`, download: name }, name) : "–";

function renderOutput(t) {
  const o = t.output;
  if (!o) return null;
  const list = (items, fn = (x) => x) => h("ul", { class: "plain" }, (items || []).map((x) => h("li", {}, fn(x))));
  switch (t.key) {
    case "requirements":
      return h("div", { class: "prose" }, h("p", {}, o.summary),
        h("h3", {}, "Functional requirements"), list(o.functional_requirements, (r) => `${r.id ? r.id + " " : ""}${r.text} (${r.priority})`),
        h("h3", {}, "Acceptance criteria"), list(o.acceptance_criteria),
        o.open_questions?.length ? [h("h3", {}, "Open questions"), list(o.open_questions)] : null);
    case "market_analysis":
      return h("div", { class: "prose" }, h("div", { class: "notice wait" }, h("p", {}, "Model-generated without internet access. Verify every claim before relying on it.")),
        h("p", {}, o.market_summary), h("h3", {}, "Differentiation"), list(o.differentiation),
        h("h3", {}, "Assumptions to verify"), list(o.assumptions_to_verify), h("h3", {}, "Risks"), list(o.risks));
    case "creative_direction":
      return h("div", { class: "prose" }, h("p", {}, o.concept), h("p", { class: "muted" }, o.tone),
        h("h3", {}, "Palette"), list(o.palette), h("h3", {}, "UX principles"), list(o.ux_principles),
        h("h3", {}, "Asset requests"), list(o.asset_requests, (a) => `${a.name}: ${a.prompt}`));
    case "architecture":
      return h("div", { class: "prose" }, h("p", {}, o.overview),
        h("h3", {}, "Components"), list(o.components, (c) => h("span", {}, h("b", {}, c.name), ` – ${c.responsibility}`)),
        h("h3", {}, "Implementation tasks"), list(o.implementation_tasks, (x) => h("span", {}, h("b", {}, `${x.id} ${x.title}`), ` – ${x.description}`)),
        o.risks?.length ? [h("h3", {}, "Risks"), list(o.risks)] : null);
    case "implementation":
      return h("div", {}, h("p", {}, o.summary),
        (o.files || []).map((f) => h("details", {}, h("summary", { class: "mono" }, f.path), pre(f.content))));
    case "review":
      return h("div", { class: "prose" }, h("p", {}, h("b", {}, o.verdict === "approve" ? "Approved. " : "Changes required. "), o.summary),
        list(o.issues, (i) => `[${i.severity}] ${i.file ? i.file + ": " : ""}${i.description}`));
    case "testing":
      return h("div", {}, h("p", {}, `${o.tests} tests, ${o.failures} failures, ${o.errors} errors, ${o.duration_ms} ms in the isolated runner.`),
        list(o.cases, (c) => h("span", { class: "status" }, lamp(c.outcome === "passed" ? "succeeded" : "failed"), h("span", { class: "mono" }, c.name))),
        h("p", {}, h("a", { href: "#/testing" }, "Full output in Testing Center")));
    case "build":
      return h("dl", { class: "kv" }, h("dt", {}, "Package"), h("dd", {}, artifactLink(o.artifact_id, "build-package.zip")),
        h("dt", {}, "Files"), h("dd", {}, String(o.files)), h("dt", {}, "Size"), h("dd", {}, bytes(o.size)),
        h("dt", {}, "SHA-256"), h("dd", { class: "mono small" }, o.sha256));
    case "release_candidate":
      return h("div", {}, h("dl", { class: "kv" },
        h("dt", {}, "Evidence report"), h("dd", {}, artifactLink(o.report_artifact_id, "release-candidate.md")),
        h("dt", {}, "Package"), h("dd", {}, artifactLink(o.package_artifact_id, "build-package.zip")),
        h("dt", {}, "Package SHA-256"), h("dd", { class: "mono small" }, o.package_sha256),
        h("dt", {}, "Tests passed"), h("dd", {}, String(o.tests_passed))),
        h("p", { class: "small muted" }, "Approving marks this bundle as a release candidate. Nothing is published or deployed."));
    case "planning_report":
      return h("p", {}, "Report: ", artifactLink(o.report_artifact_id, "planning-report.md"));
    default:
      return pre(JSON.stringify(o, null, 2));
  }
}

async function renderJob(view, id) {
  let job = await get(`/api/jobs/${id}`);
  let selected = (job.tasks.find((t) => t.status === "awaiting_approval") || job.tasks.find((t) => t.status === "running")
    || job.tasks.find((t) => t.status === "failed") || job.tasks[0]).key;

  const head = h("div", {});
  const board = h("div", { class: "mimic" });
  const detail = h("div", { class: "plate" });
  const approvalsBox = h("div", {});
  const artifactsBox = h("div", {});
  const callsBox = h("div", {});
  const logBox = h("div", { class: "log", role: "log", "aria-live": "off" });

  const refresh = async () => { job = await get(`/api/jobs/${id}`); paint(); refreshStrip(); };

  function paintHead() {
    const budget = h("input", { type: "number", min: "0.05", step: "0.05", value: job.budget_usd.toFixed(2), style: { maxWidth: "120px" } });
    const controls = [];
    if (["running", "queued", "awaiting_approval"].includes(job.status))
      controls.push(h("button", { onclick: (e) => act(e.currentTarget, async () => { await post(`/api/jobs/${id}/pause`); await refresh(); }, "Paused.") }, "Pause"));
    if (job.status === "paused")
      controls.push(h("button", { class: "primary", onclick: (e) => act(e.currentTarget, async () => { await post(`/api/jobs/${id}/resume`); await refresh(); }, "Resumed.") }, "Resume"));
    if (!["completed", "failed", "cancelled"].includes(job.status))
      controls.push(h("button", { class: "danger", onclick: (e) => { if (confirm("Cancel this job? Running stages stop and pending stages will not run.")) act(e.currentTarget, async () => { await post(`/api/jobs/${id}/cancel`); await refresh(); }, "Cancelled."); } }, "Cancel job"));
    fill(head, 
      heading(`#${job.id} ${job.title}`, null, ...controls),
      h("p", { class: "row-meta" }, status(job.status), h("span", {}, `${job.project}, ${job.pipeline} pipeline, created ${when(job.created_at)}`)),
      job.status_reason ? h("div", { class: `notice ${job.status === "failed" ? "fault" : job.status === "completed" ? "ok" : "wait"}` }, h("p", {}, job.status_reason)) : null,
      h("div", { class: "readouts" },
        h("div", { class: "readout" }, h("div", { class: "v" }, usd(job.spent_usd)), h("div", { class: "k" }, `of ${usd(job.budget_usd, 2)} budget`), meter(job.spent_usd, job.budget_usd)),
        h("div", { class: "readout" }, h("div", { class: "v" }, `${job.progress.done}/${job.progress.total}`), h("div", { class: "k" }, "Stages done")),
        h("div", { class: "readout" }, h("div", { class: "v" }, `${job.fix_cycles}/${job.max_fix_cycles}`), h("div", { class: "k" }, "Fix cycles used")),
        h("div", { class: "readout" }, h("div", { class: "row" }, budget,
          h("button", { class: "small", onclick: (e) => act(e.currentTarget, async () => { await post(`/api/jobs/${id}/budget`, { budget_usd: Number(budget.value) }); await refresh(); }, "Budget updated.") }, "Set budget")),
          h("div", { class: "k" }, "Job budget (USD)"))),
      h("details", {}, h("summary", {}, "Directive"), h("p", { class: "prose" }, job.directive)));
  }

  function paintBoard() {
    const depths = depthMap(job.tasks);
    const cols = Math.max(...Object.values(depths)) + 1;
    const rowsPerCol = {};
    const grid = h("div", { class: "mimic-grid", style: { "--cols": cols } });
    job.tasks.forEach((t, i) => {
      const c = depths[t.key];
      rowsPerCol[c] = (rowsPerCol[c] || 0) + 1;
      add(grid, h("button", { type: "button", class: `stage ${t.status}`, dataset: { key: t.key }, "aria-pressed": String(t.key === selected),
        style: { "grid-column": c + 1, "grid-row": rowsPerCol[c] },
        onclick: () => { selected = t.key; paint(); } },
        h("span", { class: "no" }, `Stage ${i + 1}`, lamp(t.status)),
        h("span", { class: "name" }, t.title),
        h("span", { class: "meta" }, statusWord(t.status), t.cost_usd ? `, ${usd(t.cost_usd)}` : "", t.requires_approval ? (t.status === "succeeded" ? ", approved" : ", needs approval") : "")));
    });
    const wires = document.createElementNS(SVG_NS, "svg");
    wires.setAttribute("class", "wires");
    wires.setAttribute("aria-hidden", "true");
    const canvas = h("div", { class: "mimic-canvas" }, wires, grid);
    fill(board, canvas);
    requestAnimationFrame(() => drawWires(canvas, job.tasks));
  }

  function paintDetail() {
    const t = job.tasks.find((x) => x.key === selected);
    const retry = t.status === "failed" ? h("button", { class: "primary", onclick: (e) => act(e.currentTarget, async () => { await post(`/api/tasks/${t.id}/retry`); await refresh(); }, "Stage queued again.") }, "Retry stage") : null;
    fill(detail, 
      h("div", { class: "page-head" }, h("h2", {}, t.title), retry),
      h("dl", { class: "kv" },
        h("dt", {}, "Status"), h("dd", {}, status(t.status)),
        h("dt", {}, "Agent"), h("dd", {}, t.agent_role.replaceAll("_", " ")),
        h("dt", {}, "Attempts"), h("dd", {}, `${t.attempts} of ${t.max_attempts}`),
        h("dt", {}, "Cost"), h("dd", {}, `${usd(t.cost_usd)} for ${t.input_tokens} input and ${t.output_tokens} output tokens`),
        t.started_at ? [h("dt", {}, "Started"), h("dd", {}, when(t.started_at))] : null,
        t.not_before ? [h("dt", {}, "Next try"), h("dd", {}, when(t.not_before))] : null),
      t.error ? h("div", { class: `notice ${t.status === "skipped" ? "" : "fault"}` }, h("p", {}, t.error)) : null,
      t.feedback ? h("div", { class: "notice wait" }, h("p", {}, h("b", {}, "Feedback for this stage: ")), pre(t.feedback)) : null,
      renderOutput(t) || h("p", { class: "muted" }, t.status === "pending" ? "Waits for earlier stages." : "No output yet."));
  }

  function paintSide() {
    approvalsList(approvalsBox, job.approvals, refresh, "No approvals pending for this job.");
    fill(artifactsBox, table([
      { label: "Artifact", render: (a) => h("span", { class: "mono" }, a.name) },
      { label: "Kind", key: "kind" },
      { label: "Size", num: true, render: (a) => bytes(a.size) },
      { label: "SHA-256", render: (a) => h("span", { class: "mono small", title: a.sha256 }, a.sha256.slice(0, 12) + "…") },
      { label: "", render: (a) => h("span", { class: "inline-actions" },
        h("a", { href: `/api/artifacts/${a.id}/download`, download: a.name }, "Download"),
        h("button", { class: "quiet small", onclick: () => preview(a) }, "Preview")) },
    ], job.artifacts) || h("p", { class: "empty" }, "No artifacts yet."));
    fill(callsBox, table([
      { label: "Time", render: (c) => clock(c.ts) },
      { label: "Stage", key: "purpose" },
      { label: "Provider / model", render: (c) => `${c.provider} / ${c.model}` },
      { label: "Tokens", num: true, render: (c) => `${c.input_tokens} / ${c.output_tokens}` },
      { label: "Cost", num: true, render: (c) => usd(c.cost_usd) },
      { label: "Result", render: (c) => c.ok ? `${c.latency_ms} ms` : h("span", { class: "status" }, lamp("failed"), c.error.slice(0, 120)) },
    ], job.calls) || h("p", { class: "empty" }, "No model calls yet."));
  }

  async function preview(a) {
    const p = await get(`/api/artifacts/${a.id}/preview`).catch((e) => toast(e.message, true));
    if (!p) return;
    const box = h("div", { class: "plate" }, h("div", { class: "page-head" }, h("h3", {}, a.name), h("button", { class: "small", onclick: () => box.remove() }, "Close")),
      p.type === "text" ? pre(p.text) : p.type === "zip" ? p.files.map((f) => h("details", {}, h("summary", { class: "mono" }, `${f.path} (${bytes(f.size)})`), f.text ? pre(f.text) : null))
        : h("p", { class: "muted" }, "Binary file. Download it to inspect."));
    add(artifactsBox, box);
    box.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function paint() { paintHead(); paintBoard(); paintDetail(); paintSide(); }

  add(view, head, h("h2", {}, "Production line"), board, h("div", { class: "split" },
    h("div", {}, detail),
    h("div", {}, h("h2", {}, "Approvals"), approvalsBox)),
  h("h2", {}, "Live log"), logBox, h("h2", {}, "Artifacts"), artifactsBox, h("h2", {}, "Model calls"), callsBox);
  paint();

  // live log over Server-Sent Events, plus a periodic refresh of the job state
  const addLine = (e) => {
    const atBottom = logBox.scrollHeight - logBox.scrollTop - logBox.clientHeight < 40;
    add(logBox, h("div", { class: `l ${e.level}` }, h("span", { class: "t" }, clock(e.ts)), e.message));
    if (atBottom) logBox.scrollTop = logBox.scrollHeight;
  };
  const initial = await get(`/api/jobs/${id}/logs`);
  initial.forEach(addLine);
  logBox.scrollTop = logBox.scrollHeight;
  const last = initial.length ? initial[initial.length - 1].id : 0;
  const es = new EventSource(`/api/jobs/${id}/stream?after=${last}`);
  let pending = null;
  es.addEventListener("log", (ev) => {
    addLine(JSON.parse(ev.data));
    clearTimeout(pending);
    pending = setTimeout(() => refresh().catch(() => {}), 600);
  });
  const timer = setInterval(() => { if (!["completed", "failed", "cancelled"].includes(job.status)) refresh().catch(() => {}); }, 15000);
  const onResize = () => { const c = board.querySelector(".mimic-canvas"); if (c) drawWires(c, job.tasks); };
  window.addEventListener("resize", onResize);
  onLeave(() => { es.close(); clearInterval(timer); clearTimeout(pending); window.removeEventListener("resize", onResize); });
}
