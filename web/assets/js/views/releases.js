// Release Center: release candidates from jobs, GitHub Actions builds and APK import, Google Play status.
import { get, post } from "../api.js";
import { h, clear, field, when, act, table, status, lamp, bytes, pre, add, fill } from "../dom.js";
import { go, refreshStrip } from "../app.js";
import { heading } from "./shared.js";

const runState = (r) => r.status !== "completed" ? (r.status === "queued" ? "queued" : "running") : r.conclusion === "success" ? "succeeded" : r.conclusion === "cancelled" ? "cancelled" : "failed";

export async function render(view) {
  const [gh, rcs, apks] = await Promise.all([get("/api/github/status"), get("/api/releases"), get("/api/artifacts?kind=apk&limit=50")]);

  add(view, heading("Release Center", "Release candidates, Android builds from GitHub Actions and store publishing. Publishing, signing and production deployment always wait for your explicit approval."));

  // release candidates from jobs
  add(view, h("h2", {}, "Release candidates"),
    table([
      { label: "Job", render: (r) => `#${r.job_id} ${r.job_title}` },
      { label: "State", render: (r) => status(r.status) },
      { label: "Tests", render: (r) => r.output?.tests_passed != null ? `${r.output.tests_passed} passed` : "–" },
      { label: "Finished", render: (r) => when(r.finished_at) },
    ], rcs, (r) => go(`#/jobs/${r.job_id}`)) || h("p", { class: "empty" }, "No release candidates yet. A job produces one after its build stage passes; you then approve or reject it on the job page."));

  // GitHub Actions
  add(view, h("h2", {}, "Android builds on GitHub Actions"));
  if (!gh.configured) {
    add(view, h("div", { class: "notice wait" },
      h("p", {}, "GitHub is not connected. Add a GitHub provider with a fine-grained token limited to proextremeflow/plot-armor-android (Actions read and write, Contents read, Metadata read; add Pull requests, Checks and Commit statuses read for the PR view), list the repository as allowed, and run the connection test."),
      h("p", {}, h("button", { class: "primary", onclick: () => go("#/agents/providers") }, "Add GitHub"))));
  } else {
    if (gh.last_test_ok === false) add(view, h("div", { class: "notice fault" }, h("p", {}, `GitHub connection test failed: ${gh.last_test_message}`)));
    const repos = [...new Set([...gh.projects.map((p) => p.repo), ...gh.allowed_repos])].filter((r) => gh.allowed_repos.includes(r));
    if (!repos.length) add(view, h("p", { class: "empty" }, "No allowed repository is linked to a project yet."));
    for (const repo of repos) add(view, repoPanel(repo, gh.projects.find((p) => p.repo === repo)));
  }

  // imported APKs
  add(view, h("h2", {}, "Imported APKs"),
    table([
      { label: "File", render: (a) => h("span", { class: "mono" }, a.name) },
      { label: "From", render: (a) => a.meta?.repo ? `${a.meta.repo} run ${a.meta.workflow_run ?? "?"}` : "–" },
      { label: "Commit", render: (a) => h("span", { class: "mono" }, (a.meta?.head_sha || "").slice(0, 12) || "–") },
      { label: "Size", num: true, render: (a) => bytes(a.size) },
      { label: "SHA-256", render: (a) => h("span", { class: "mono small", title: a.sha256 }, `${a.sha256.slice(0, 16)}…`) },
      { label: "", render: (a) => h("a", { href: `/api/artifacts/${a.id}/download`, download: a.name }, "Download") },
    ], apks) || h("p", { class: "empty" }, "No APKs imported yet. Import one from a successful workflow run above."),
    h("p", { class: "small muted" }, "Debug APKs from CI are for testing on your own devices. Check the SHA-256 after downloading to your phone if you sideload them."));

  // Google Play
  const play = gh.play;
  add(view, h("h2", {}, "Google Play"), h("div", { class: "plate" },
    h("p", {}, h("span", { class: "status" }, lamp("idle"), h("b", {}, "Not implemented")), " ", play.detail),
    h("h3", {}, "Needed before it can be built"), h("ul", { class: "plain" }, play.requirements.map((r) => h("li", {}, r)))));
}

function repoPanel(repo, project) {
  const [owner, name] = repo.split("/");
  const base = `/api/github/repos/${encodeURIComponent(owner)}/${encodeURIComponent(name)}`;
  const runsBox = h("div", {}, h("p", { class: "muted" }, "Loading runs…"));
  const artBox = h("div", {});
  const wfBox = h("div", {});
  const prBox = h("div", {}, h("p", { class: "muted" }, "Loading pull requests…"));
  const panel = h("div", { class: "plate" },
    h("div", { class: "page-head" }, h("h3", {}, repo), h("button", { class: "small", onclick: () => load() }, "Refresh")),
    wfBox, h("h3", {}, "Pull requests"), prBox, h("h3", {}, "Recent runs"), runsBox, artBox);

  async function loadPulls() {
    try {
      const prs = await get(`${base}/pulls?state=open`);
      fill(prBox, table([
        { label: "PR", render: (x) => `#${x.number} ${x.title}` },
        { label: "Branch", render: (x) => h("span", { class: "mono" }, `${x.head} → ${x.base}`) },
        { label: "State", render: (x) => x.draft ? "draft" : x.state },
        { label: "Checks", render: (x) => checksCell(x) },
        { label: "Updated", render: (x) => when(x.updated_at) },
        { label: "", render: (x) => h("a", { href: x.html_url, target: "_blank", rel: "noopener noreferrer", onclick: (e) => e.stopPropagation() }, "GitHub") },
      ], prs) || h("p", { class: "empty" }, "No open pull requests."),
      h("p", { class: "hint" }, "Read-only. The lab never comments on, approves or merges pull requests; merging stays with you on GitHub."));
    } catch (err) {
      fill(prBox, h("div", { class: "notice fault" }, h("p", {}, err.status === 403
        ? "The GitHub token cannot read pull requests. Add Pull requests: read and Checks: read to the fine-grained token."
        : err.message)));
    }
  }

  function checksCell(pr) {
    const cell = h("span", {}, h("button", { class: "small", onclick: (e) => { e.stopPropagation(); act(e.currentTarget, async () => {
      const c = await get(`${base}/pulls/${pr.number}/checks`);
      const state = { passing: "succeeded", failing: "failed", pending: "running", none: "skipped" }[c.verdict];
      const failed = c.checks.filter((k) => ["failure", "timed_out", "cancelled", "action_required", "startup_failure"].includes(k.conclusion));
      fill(cell, h("span", { class: "status", title: c.checks.map((k) => `${k.name}: ${k.conclusion || k.status}`).join("\n") },
        lamp(state), `${c.verdict} (${c.checks.length})`),
        failed.length ? h("span", { class: "small muted" }, ` failed: ${failed.map((k) => k.name).join(", ")}`) : null);
    }); } }, "Check"));
    return cell;
  }

  async function load() {
    loadPulls();
    try {
      const [wfs, runs] = await Promise.all([get(`${base}/workflows`), get(`${base}/runs`)]);
      paintWorkflows(wfs);
      fill(runsBox, table([
        { label: "Run", render: (r) => `#${r.run_number} ${r.name}` },
        { label: "Branch", render: (r) => h("span", { class: "mono" }, r.branch) },
        { label: "Commit", render: (r) => h("span", { class: "mono" }, r.sha) },
        { label: "Result", render: (r) => status(runState(r)) },
        { label: "Started", render: (r) => when(r.created_at) },
        { label: "", render: (r) => h("a", { href: r.html_url, target: "_blank", rel: "noopener noreferrer", onclick: (e) => e.stopPropagation() }, "GitHub") },
      ], runs, (r) => openRun(r)) || h("p", { class: "empty" }, "No workflow runs yet."));
    } catch (err) {
      fill(runsBox, h("div", { class: "notice fault" }, h("p", {}, err.message)));
    }
  }

  function paintWorkflows(wfs) {
    const select = h("select", {}, wfs.filter((w) => w.state === "active").map((w) => h("option", { value: w.id }, `${w.name}${w.protected ? " (protected)" : ""}`)));
    const ref = h("input", { type: "text", value: project?.branch || "main", pattern: "[A-Za-z0-9._/-]+" });
    const btn = h("button", { type: "submit" }, "Request a run");
    fill(wfBox, wfs.length ? h("form", { class: "row", onsubmit: (e) => { e.preventDefault(); act(btn, async () => {
      const wf = wfs.find((w) => String(w.id) === select.value);
      await post(`${base}/workflows/${wf.id}/dispatch`, { ref: ref.value.trim(), workflow_name: wf.name });
      refreshStrip();
    }, "Run requested. Approve it under Waiting for you in Command Center."); } },
    field("Workflow", select), field("Branch", ref), btn,
    h("p", { class: "hint" }, "Requesting a run creates an approval. Workflows whose name mentions release, sign, publish, deploy, Play or production need the workflow name typed to approve."))
      : h("p", { class: "empty" }, "No workflows found in this repository."));
  }

  async function openRun(r) {
    fill(artBox, h("p", { class: "muted" }, `Loading artifacts of run #${r.run_number}…`));
    try {
      const arts = await get(`${base}/runs/${r.id}/artifacts`);
      fill(artBox, h("h3", {}, `Artifacts of run #${r.run_number}`), table([
        { label: "Artifact", render: (a) => h("span", { class: "mono" }, a.name) },
        { label: "Size", num: true, render: (a) => bytes(a.size) },
        { label: "Expires", render: (a) => a.expired ? "expired" : when(a.expires_at) },
        { label: "", render: (a) => a.expired ? "–" : h("button", { class: "small", onclick: (e) => act(e.currentTarget, async () => {
          const res = await post(`${base}/artifacts/${a.id}/import`);
          fill(artBox, h("div", { class: "notice ok" }, h("p", {}, `Imported ${res.stored.length} file(s), ${res.apk_count} APK/AAB.`),
            pre(res.stored.map((s) => `${s.name}  ${bytes(s.size)}  sha256 ${s.sha256}`).join("\n"))));
        }, "Artifact imported. Reload the page to see it under Imported APKs.") }, "Import") },
      ], arts) || h("p", { class: "empty" }, "This run has no artifacts."));
    } catch (err) {
      fill(artBox, h("div", { class: "notice fault" }, h("p", {}, err.message)));
    }
  }

  load();
  return panel;
}
