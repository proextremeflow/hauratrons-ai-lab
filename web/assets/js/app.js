// Application shell: sign-in, navigation, annunciator strip and routing.
import { api, get, post, setCsrf, setUnauthorizedHandler, setStepUpHandler } from "./api.js";
import { h, clear, lamp, usd, toast, act, field, add, fill } from "./dom.js";
import { passkeysSupported, registerPasskey, signInWithPasskey, stepUpWithPasskey } from "./passkey.js";

const SECTIONS = [
  { id: "command", label: "Command Center", load: () => import("./views/command.js") },
  { id: "projects", label: "Projects", load: () => import("./views/projects.js") },
  { id: "agents", label: "Agent Registry", load: () => import("./views/agents.js") },
  { id: "ops", label: "Live Operations", load: () => import("./views/ops.js") },
  { id: "assets", label: "Asset Factory", load: () => import("./views/assets.js") },
  { id: "knowledge", label: "Knowledge Base", load: () => import("./views/knowledge.js") },
  { id: "testing", label: "Testing Center", load: () => import("./views/testing.js") },
  { id: "releases", label: "Release Center", load: () => import("./views/releases.js") },
  { id: "finance", label: "Finance", load: () => import("./views/finance.js") },
  { id: "iot", label: "IoT Devices", load: () => import("./views/iot.js") },
  { id: "security", label: "Security", load: () => import("./views/security.js") },
];

// Which permission a section needs before it is shown. The server enforces the same rules
// (hal/security/rbac.py); hiding a section is only a convenience.
const SECTION_PERM = { command: "overview.read", projects: "project.read", agents: "agent.read", ops: "ops.read",
  assets: "artifact.read", knowledge: "knowledge.read", testing: "job.read", releases: "project.read",
  finance: "finance.read", iot: "device.read", security: "self" };
const allowed = (s) => (state.user?.permissions || []).includes(SECTION_PERM[s.id]);

const root = document.getElementById("app");
const state = { user: null, cleanup: [], approvals: 0 };
export const app = state;

export function onLeave(fn) { state.cleanup.push(fn); }
export function go(hash) { if (location.hash === hash) route(); else location.hash = hash; }

// --- sign-in ------------------------------------------------------------------------
function signIn(message) {
  stopShell();
  const user = h("input", { type: "text", autocomplete: "username", required: true, autocapitalize: "none", spellcheck: "false" });
  const pass = h("input", { type: "password", autocomplete: "current-password", required: true });
  const code = h("input", { type: "text", inputmode: "numeric", autocomplete: "one-time-code", maxlength: 6, pattern: "[0-9]*" });
  const codeField = field("Authenticator code", code, "Only needed when two-factor sign-in is on.");
  const err = h("p", { class: "notice fault", hidden: !message, role: "alert" }, message || "");
  const submit = h("button", { class: "primary", type: "submit" }, "Sign in");
  const form = h("form", { class: "plate", onsubmit: async (e) => {
    e.preventDefault();
    err.hidden = true;
    submit.disabled = true;
    try {
      await post("/api/auth/login", { username: user.value, password: pass.value, totp_code: code.value });
      await enter();
    } catch (ex) {
      err.textContent = ex.message;
      err.hidden = false;
      pass.value = "";
      code.value = "";
    } finally { submit.disabled = false; }
  } },
    h("div", { class: "lamps", "aria-hidden": "true" }, lamp("succeeded"), lamp("awaiting_approval"), lamp("pending")),
    h("h1", {}, "Hauratrons AI Lab"),
    h("p", { class: "muted" }, "Private studio control plane. Reachable only on the studio tailnet; invited accounts only."),
    passkeysSupported() ? h("div", { class: "actions" }, h("button", { type: "button", class: "primary", onclick: async (e) => {
      err.hidden = true;
      e.currentTarget.disabled = true;
      try { await signInWithPasskey(); await enter(); }
      catch (ex) { err.textContent = ex.name === "NotAllowedError" ? "Passkey sign-in was cancelled." : ex.message; err.hidden = false; }
      finally { e.currentTarget.disabled = false; }
    } }, "Sign in with passkey")) : null,
    h("p", { class: "small muted" }, "Or use your password and authenticator code:"),
    err, field("Username", user), field("Password", pass), codeField,
    h("div", { class: "actions" }, submit));
  fill(root, h("main", { class: "signin" }, form));
  user.focus();
}

// After any sign-in: load the account, then either the enrolment screen or the shell.
async function enter() {
  const me = await api("/api/auth/me");
  setCsrf(me.csrf_token);
  state.user = me;
  if (me.enrolment_required) enrol();
  else startShell();
}

// First sign-in of an account without a second factor: nothing else is reachable until a
// passkey or an authenticator app is enrolled (the server enforces this too).
function enrol() {
  stopShell();
  const box = h("div", { class: "plate" });
  const err = h("p", { class: "notice fault", hidden: true, role: "alert" });
  const pkBtn = h("button", { class: "primary", type: "button", onclick: async () => {
    err.hidden = true;
    pkBtn.disabled = true;
    try { await registerPasskey("This device"); await enter(); }
    catch (ex) { err.textContent = ex.name === "NotAllowedError" ? "Passkey creation was cancelled." : ex.message; err.hidden = false; }
    finally { pkBtn.disabled = false; }
  } }, "Create a passkey on this device");
  const totpBox = h("div", {});
  fill(box, h("h1", {}, "Secure your account"),
    h("p", {}, "Before you can use the lab, add a second factor. A passkey (Face ID, fingerprint or a security key) is recommended."),
    err, passkeysSupported() ? h("div", { class: "actions" }, pkBtn) : h("p", { class: "muted" }, "This browser has no passkey support."),
    h("details", {}, h("summary", {}, "Use an authenticator app instead"), totpBox),
    h("div", { class: "actions" }, h("button", { class: "small", onclick: async () => { await act(null, () => post("/api/auth/logout")); signIn(); } }, "Sign out")));
  import("./views/security.js").then((m) => add(totpBox, m.totpPanel(state.user, () => enter())));
  fill(root, h("main", { class: "signin" }, box));
}

// Step-up: confirm with a passkey or a fresh authenticator code before a sensitive action.
function stepUp() {
  return new Promise((resolve) => {
    const code = h("input", { type: "text", inputmode: "numeric", autocomplete: "one-time-code", maxlength: 6 });
    const err = h("p", { class: "notice fault", hidden: true, role: "alert" });
    const dlg = h("dialog", { class: "plate stepup", "aria-labelledby": "stepup-title" });
    const done = (ok) => { dlg.close(); dlg.remove(); resolve(ok); };
    const fail = (ex) => { err.textContent = ex.name === "NotAllowedError" ? "Cancelled." : ex.message; err.hidden = false; };
    add(dlg, h("h2", { id: "stepup-title" }, "Confirm it is you"),
      h("p", {}, "This action changes money, secrets, deployments, infrastructure or accounts."), err,
      state.user?.passkeys && passkeysSupported() ? h("div", { class: "actions" }, h("button", { class: "primary", type: "button",
        onclick: async () => { try { await stepUpWithPasskey(); done(true); } catch (ex) { fail(ex); } } }, "Use passkey")) : null,
      state.user?.totp_enabled ? h("form", { onsubmit: async (e) => { e.preventDefault();
        try { await post("/api/auth/step-up", { code: code.value }); done(true); } catch (ex) { fail(ex); code.value = ""; } } },
      field("Authenticator code", code), h("div", { class: "actions" }, h("button", { type: "submit" }, "Confirm"))) : null,
      h("div", { class: "actions" }, h("button", { class: "small quiet", type: "button", onclick: () => done(false) }, "Cancel")));
    document.body.append(dlg);
    dlg.showModal();
  });
}
setStepUpHandler(stepUp);

// --- shell -------------------------------------------------------------------------------
let stripTimer = null;
let navEl, mainEl, stripEl, railEl;

function stopShell() {
  clearInterval(stripTimer);
  window.removeEventListener("hashchange", route);
  state.cleanup.splice(0).forEach((fn) => { try { fn(); } catch { /* ignore */ } });
}

function startShell() {
  navEl = h("nav", { class: "nav", "aria-label": "Sections" },
    SECTIONS.filter(allowed).map((s) => h("a", { href: `#/${s.id}`, dataset: { id: s.id }, onclick: () => railEl.classList.remove("open") }, s.label)));
  railEl = h("aside", { class: "rail" },
    h("div", { class: "brand" }, h("b", {}, "Hauratrons AI Lab"), h("span", {}, "Production control")),
    navEl,
    h("div", { class: "rail-foot" }, h("div", {}, `Signed in as ${state.user.username} (${state.user.role})`),
      h("button", { class: "small", onclick: async () => { await act(null, () => post("/api/auth/logout")); signIn(); } }, "Sign out"),
      h("button", { class: "small quiet menu-only", onclick: () => railEl.classList.remove("open") }, "Close menu")));
  stripEl = h("div", { class: "strip", role: "status", "aria-live": "polite" });
  mainEl = h("main", { class: "main", id: "main", tabindex: "-1" });
  const topbar = h("header", { class: "topbar" }, h("b", {}, "Hauratrons AI Lab"),
    h("button", { class: "small", "aria-label": "Open sections menu", onclick: () => railEl.classList.add("open") }, "Sections"));
  fill(root, h("div", { class: "shell" }, railEl, h("div", {}, topbar, h("div", { class: "main-wrap" }, mainEl))));
  window.addEventListener("hashchange", route);
  refreshStrip();
  stripTimer = setInterval(refreshStrip, 10000);
  if (!location.hash) location.hash = "#/command";
  else route();
}

export async function refreshStrip() {
  try {
    const [st, ov] = await Promise.all([get("/api/system/status"), get("/api/overview")]);
    state.approvals = ov.pending_approvals;
    const providersOk = st.providers.filter((p) => p.enabled && p.last_test_ok).length;
    const budget = ov.global_monthly_budget_usd;
    fill(stripEl, 
      h("div", { class: "cell" }, lamp(st.worker.online ? "succeeded" : "failed"), "Worker", h("small", {}, st.worker.online ? "online" : "offline")),
      h("div", { class: "cell", title: st.runner.reason }, lamp(st.runner.ready ? "succeeded" : "failed"), "Runner",
        h("small", {}, st.runner.ready ? "isolated" : "not ready")),
      h("div", { class: "cell" }, lamp(providersOk ? "succeeded" : "pending"), "Providers", h("small", {}, `${providersOk} verified`)),
      h("div", { class: "cell" }, lamp(ov.pending_approvals ? "awaiting_approval" : "pending"),
        h("a", { href: "#/command" }, "Approvals"), h("small", {}, String(ov.pending_approvals))),
      h("div", { class: "cell" }, "This month", h("b", {}, usd(ov.month_spend_usd, 2)),
        h("small", {}, budget > 0 ? `of ${usd(budget, 0)}` : "paid calls blocked")));
    const cmd = navEl.querySelector('[data-id="command"]');
    cmd.querySelector(".count")?.remove();
    if (ov.pending_approvals) add(cmd, h("span", { class: "count", "aria-label": `${ov.pending_approvals} approvals waiting` }, ov.pending_approvals));
  } catch { /* the strip is best-effort */ }
}

async function route() {
  state.cleanup.splice(0).forEach((fn) => { try { fn(); } catch { /* ignore */ } });
  const parts = location.hash.replace(/^#\/?/, "").split("/");
  let section = parts[0] || "command";
  let args = parts.slice(1);
  if (section === "jobs") { section = "projects"; args = ["job", ...args]; }
  const visible = SECTIONS.filter(allowed);
  const def = visible.find((s) => s.id === section) || visible[0] || SECTIONS.find((s) => s.id === "security");
  navEl.querySelectorAll("a").forEach((a) => a.removeAttribute("aria-current"));
  navEl.querySelector(`[data-id="${def.id}"]`)?.setAttribute("aria-current", "page");
  fill(mainEl, stripEl, h("p", { class: "muted" }, "Loading…"));
  try {
    const mod = await def.load();
    const view = h("div", {});
    await mod.render(view, args);
    fill(mainEl, stripEl, view);
    document.title = `${def.label} – Hauratrons AI Lab`;
    mainEl.focus({ preventScroll: true });
  } catch (e) {
    fill(mainEl, stripEl, h("div", { class: "notice fault" }, h("p", {}, e.message || String(e))));
  }
}

setUnauthorizedHandler(() => signIn("Your session has ended. Sign in again."));

(async function boot() {
  try {
    await enter();
  } catch (e) {
    if (e.status === 401) signIn();
    else fill(root, h("div", { class: "signin" }, h("p", { class: "notice fault" }, e.message)));
  }
})();

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});

export { toast };
