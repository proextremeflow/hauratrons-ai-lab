// Safe DOM construction: text is always inserted as text nodes, never as HTML.

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") {
      // CSSOM only: the CSP forbids inline style attributes.
      for (const [prop, val] of Object.entries(v)) el.style.setProperty(prop, String(val));
    }
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else if (k === "checked" || k === "disabled" || k === "selected" || k === "hidden" || k === "required") el[k] = !!v;
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

export function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }

// Use these instead of the native Element.append, which turns arrays and null into text.
export function add(el, ...children) { return append(el, children); }
export function fill(el, ...children) { return append(clear(el), children); }

export const usd = (v, digits) => {
  const n = Number(v || 0);
  const d = digits ?? (Math.abs(n) < 1 && n !== 0 ? 4 : 2);
  return `$${n.toFixed(d)}`;
};

export function when(iso) {
  if (!iso) return "–";
  const d = new Date(iso);
  const s = (Date.now() - d.getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export const clock = (iso) => iso ? new Date(iso).toLocaleTimeString(undefined, { hour12: false }) : "";

export const bytes = (n) => {
  n = Number(n || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
};

const LAMP = {
  succeeded: "ok", completed: "ok", passed: "ok", approved: "ok", active: "ok", true: "ok",
  running: "run", queued: "idle", ready: "idle", pending: "idle", submitted: "run",
  awaiting_approval: "wait", paused: "wait", lab: "wait", planned: "idle",
  failed: "fault", error: "fault", timeout: "fault", rejected: "fault", false: "fault",
  cancelled: "idle", skipped: "idle", retired: "idle",
};
const WORDS = {
  awaiting_approval: "Waiting for you", succeeded: "Done", completed: "Completed", running: "Running", queued: "Queued",
  ready: "Ready", pending: "Waiting on inputs", failed: "Failed", cancelled: "Cancelled", paused: "Paused",
  skipped: "Skipped", passed: "Passed", approved: "Approved", rejected: "Rejected", timeout: "Timed out",
};

export const lamp = (state) => h("span", { class: `lamp ${LAMP[String(state)] || "idle"}`, "aria-hidden": "true" });
export const statusWord = (state) => WORDS[state] || String(state || "").replaceAll("_", " ");
export const status = (state) => h("span", { class: "status" }, lamp(state), statusWord(state));

export function meter(value, max) {
  const pct = max > 0 ? Math.min(100, (value / max) * 100) : 0;
  const cls = max > 0 && value > max ? "over" : pct > 80 ? "hot" : "";
  return h("div", { class: `meter ${cls}`, role: "meter", "aria-valuemin": 0, "aria-valuemax": max || 0, "aria-valuenow": value },
    h("i", { style: { width: `${pct}%` } }));
}

let toastTimer;
export function toast(message, fault = false) {
  document.querySelector(".toast")?.remove();
  const t = h("div", { class: `toast${fault ? " fault" : ""}`, role: "status" }, message);
  document.body.append(t);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.remove(), fault ? 7000 : 3500);
}

// Runs an async action from a button: disables it while running and reports errors.
export async function act(button, fn, done) {
  if (button) button.disabled = true;
  try {
    const r = await fn();
    if (done) toast(done);
    return r;
  } catch (e) {
    toast(e.message || String(e), true);
    return undefined;
  } finally {
    if (button) button.disabled = false;
  }
}

export function field(labelText, input, hint) {
  const id = input.id || `f-${Math.random().toString(36).slice(2, 9)}`;
  input.id = id;
  return h("div", {}, h("label", { for: id }, labelText), input, hint ? h("p", { class: "hint" }, hint) : null);
}

export function table(columns, rows, onRow) {
  if (!rows.length) return null;
  return h("div", { class: "table-wrap" }, h("table", {},
    h("thead", {}, h("tr", {}, columns.map((c) => h("th", { class: c.num ? "num" : "" }, c.label)))),
    h("tbody", {}, rows.map((r) => h("tr", onRow ? { class: "link", tabindex: 0, onclick: () => onRow(r),
      onkeydown: (e) => { if (e.key === "Enter") onRow(r); } } : {},
      columns.map((c) => h("td", { class: c.num ? "num" : "" }, c.render ? c.render(r) : r[c.key])))))));
}

export function pre(text, cls = "out") { return h("pre", { class: cls }, text ?? ""); }
