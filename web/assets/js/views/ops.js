// Live Operations: worker and runner state, isolation evidence, running stages and the live log of all jobs.
import { get } from "../api.js";
import { h, clear, when, clock, lamp, table, status, add, fill } from "../dom.js";
import { go, onLeave } from "../app.js";
import { heading } from "./shared.js";

const ISOLATION_CHECKS = [
  ["network_isolated", "No network interface other than loopback", true],
  ["network_reachable", "Outbound connection attempt", false],
  ["docker_socket_present", "Docker socket visible", false],
  ["root_fs_read_only", "Root file system is read-only", true],
  ["privilege_drop", "Each execution drops to an unprivileged user", true],
];

export async function render(view) {
  const plantBox = h("div", {});
  const runningBox = h("div", {});
  const logBox = h("div", { class: "log tall", role: "log" });
  const follow = h("input", { type: "checkbox", checked: true });

  add(view, 
    heading("Live Operations", "What the worker and the isolated runner are doing right now."),
    plantBox,
    h("h2", {}, "Running and waiting stages"), runningBox,
    h("div", { class: "page-head" }, h("h2", {}, "Live log, all jobs"), h("label", { class: "check" }, follow, " Follow new lines")),
    logBox);

  async function paintPlant() {
    const s = await get("/api/system/status");
    const iso = s.runner.heartbeat?.isolation || {};
    fill(plantBox, h("div", { class: "grid two" },
      h("div", { class: "plate" },
        h("h3", {}, h("span", { class: "status" }, lamp(s.worker.online ? "succeeded" : "failed"), "Worker")),
        h("dl", { class: "kv" },
          h("dt", {}, "State"), h("dd", {}, s.worker.online ? "Online" : "Offline: no heartbeat for 30 seconds"),
          h("dt", {}, "Last heartbeat"), h("dd", {}, s.worker.last_seen ? when(s.worker.last_seen) : "never"),
          h("dt", {}, "Current stage"), h("dd", {}, s.worker.info?.current || "idle"),
          h("dt", {}, "Stages executed since start"), h("dd", {}, String(s.worker.info?.executed ?? 0)))),
      h("div", { class: "plate" },
        h("h3", {}, h("span", { class: "status" }, lamp(s.runner.ready ? "succeeded" : "failed"), "Isolated runner")),
        h("p", { class: "small" }, s.runner.reason),
        h("dl", { class: "kv" }, ISOLATION_CHECKS.map(([key, label, good]) => {
          const v = iso[key];
          const ok = v === undefined ? null : Boolean(v) === good;
          return [h("dt", {}, label), h("dd", {}, h("span", { class: "status" }, lamp(ok === null ? "idle" : ok ? "succeeded" : "failed"),
            v === undefined ? "not reported" : String(v)))];
        }),
        h("dt", {}, "Effective capabilities"), h("dd", { class: "mono" }, iso.cap_eff || "–"),
        h("dt", {}, "Self-check"), h("dd", {}, iso.checked_at ? when(new Date(iso.checked_at * 1000).toISOString()) : "–")))));
  }

  async function paintRunning() {
    const jobs = await get("/api/jobs?limit=20");
    const active = jobs.filter((j) => ["running", "queued", "awaiting_approval", "paused"].includes(j.status));
    const details = await Promise.all(active.slice(0, 8).map((j) => get(`/api/jobs/${j.id}`).catch(() => null)));
    const rows = [];
    details.filter(Boolean).forEach((j) => j.tasks.filter((t) => ["running", "ready", "awaiting_approval"].includes(t.status) || (t.status === "failed" && j.status === "paused"))
      .forEach((t) => rows.push({ job: j, t })));
    fill(runningBox, table([
      { label: "Job", render: (r) => `#${r.job.id} ${r.job.title}` },
      { label: "Stage", render: (r) => r.t.title },
      { label: "Status", render: (r) => status(r.t.status) },
      { label: "Attempt", render: (r) => `${r.t.attempts}/${r.t.max_attempts}` },
      { label: "Started", render: (r) => r.t.started_at ? when(r.t.started_at) : "–" },
    ], rows, (r) => go(`#/jobs/${r.job.id}`)) || h("p", { class: "empty" }, "Nothing is running. Start a job in Command Center."));
  }

  const addLine = (e) => {
    add(logBox, h("div", { class: `l ${e.level}` }, h("span", { class: "t" }, clock(e.ts)),
      e.job_id ? h("a", { class: "j", href: `#/jobs/${e.job_id}` }, `#${e.job_id}`) : null, " ", e.message));
    while (logBox.childElementCount > 2000) logBox.firstChild.remove();
    if (follow.checked) logBox.scrollTop = logBox.scrollHeight;
  };

  await Promise.all([paintPlant(), paintRunning()]);
  const recent = await get("/api/logs/recent?limit=200");
  recent.forEach(addLine);
  const last = recent.length ? recent[recent.length - 1].id : 0;
  const es = new EventSource(`/api/logs/stream?after=${last}`);
  es.addEventListener("log", (ev) => addLine(JSON.parse(ev.data)));
  const timer = setInterval(() => { paintPlant().catch(() => {}); paintRunning().catch(() => {}); }, 8000);
  onLeave(() => { es.close(); clearInterval(timer); });
}
