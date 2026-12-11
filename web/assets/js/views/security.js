// Security: posture checklist, password, two-factor sign-in, sessions and the audit log.
import { get, post, put, del } from "../api.js";
import { h, clear, field, when, act, table, lamp, add, fill } from "../dom.js";
import { go, app } from "../app.js";
import { heading } from "./shared.js";
import { passkeysSupported, registerPasskey } from "../passkey.js";

const can = (me, perm) => (me.permissions || []).includes(perm);

export async function render(view) {
  const me = await get("/api/auth/me");
  const isOwner = can(me, "security.posture");
  const [posture, sessions, audit, keys, users] = await Promise.all([isOwner ? get("/api/security/posture") : [],
    get("/api/security/sessions"), can(me, "audit.read") ? get("/api/security/audit?limit=100") : [], get("/api/auth/passkeys"),
    can(me, "users.manage") ? get("/api/users").catch(() => null) : null]);
  const failing = posture.filter((c) => !c.ok).length;

  add(view, 
    heading("Security", "How this installation is protected, and who did what."),
    isOwner ? h("h2", {}, failing ? `Posture: ${failing} item${failing > 1 ? "s" : ""} need attention` : "Posture: all checks pass") : null,
    !isOwner ? null : h("div", { class: "plate" }, h("ul", { class: "checks" }, posture.map((c) => h("li", {},
      h("span", { class: "status" }, lamp(c.ok ? "succeeded" : "failed"), c.check),
      c.fix ? h("span", { class: "small muted" }, ` ${c.fix}`) : null)))),
    h("div", { class: "grid two" }, passwordForm(), totpPanel(me), passkeyPanel(keys)),
    users ? usersPanel(users) : null,
    h("h2", {}, "Signed-in sessions"),
    table([
      { label: "Started", render: (s) => when(s.created_at) },
      { label: "Last active", render: (s) => when(s.last_seen_at) },
      { label: "Address", render: (s) => h("span", { class: "mono" }, s.ip) },
      { label: "Browser", render: (s) => h("span", { class: "small" }, (s.user_agent || "").slice(0, 90)) },
      { label: "", render: (s) => s.current ? "This session" : h("button", { class: "small", onclick: (e) => act(e.currentTarget, async () => {
        await del(`/api/security/sessions/${s.id}`); go("#/security"); }, "Session signed out.") }, "Sign out") },
    ], sessions),
    can(me, "audit.read") ? h("h2", {}, "Audit log") : null,
    !can(me, "audit.read") ? null : table([
      { label: "Time", render: (e) => when(e.ts) },
      { label: "Who", key: "actor" },
      { label: "Action", render: (e) => e.action.replaceAll("_", " ") },
      { label: "Target", render: (e) => h("span", { class: "mono small" }, e.target || "") },
      { label: "Result", render: (e) => h("span", { class: "status" }, lamp(e.outcome === "ok" ? "succeeded" : "failed"), e.outcome) },
      { label: "Address", render: (e) => h("span", { class: "mono small" }, e.ip || "") },
    ], audit) || h("p", { class: "empty" }, "No audit events yet."),
    h("p", { class: "small muted" }, "The audit log keeps sign-ins, changes to keys and limits, approvals, downloads and job actions. Secret values are never written to it."));
}

function passwordForm() {
  const current = h("input", { type: "password", autocomplete: "current-password", required: true });
  const next = h("input", { type: "password", autocomplete: "new-password", required: true, minlength: 14 });
  const again = h("input", { type: "password", autocomplete: "new-password", required: true, minlength: 14 });
  const save = h("button", { class: "primary", type: "submit" }, "Change password");
  return h("form", { class: "plate", onsubmit: (e) => { e.preventDefault(); act(save, async () => {
    if (next.value !== again.value) throw new Error("The new passwords do not match.");
    await post("/api/auth/password", { current_password: current.value, new_password: next.value });
    current.value = next.value = again.value = "";
  }, "Password changed. Other sessions were signed out."); } },
  h("h3", {}, "Password"),
  field("Current password", current), field("New password", next, "At least 14 characters. A passphrase of several words works well."), field("New password again", again),
  h("div", { class: "actions" }, save));
}

function passkeyPanel(keys) {
  const name = h("input", { type: "text", maxlength: 64, value: "Phone" });
  const addBtn = h("button", { class: "primary", type: "submit" }, "Add passkey");
  return h("div", { class: "plate" }, h("h3", {}, "Passkeys"),
    keys.length ? h("ul", {}, keys.map((k) => h("li", {}, `${k.name} `, h("span", { class: "small muted" }, k.last_used_at ? `last used ${when(k.last_used_at)}` : "not used yet"), " ",
      h("button", { class: "small", onclick: (e) => act(e.currentTarget, async () => { await del(`/api/auth/passkeys/${k.id}`); go("#/security"); }, "Passkey removed.") }, "Remove"))))
      : h("p", { class: "muted" }, "No passkey yet."),
    passkeysSupported() ? h("form", { onsubmit: (e) => { e.preventDefault(); act(addBtn, async () => { await registerPasskey(name.value); go("#/security"); }, "Passkey added."); } },
      field("Name", name), h("div", { class: "actions" }, addBtn)) : h("p", { class: "small muted" }, "This browser cannot create passkeys."));
}

function usersPanel(users) {
  const uname = h("input", { type: "text", required: true, maxlength: 64, autocapitalize: "none" });
  const role = h("select", {}, ["collaborator", "viewer", "owner"].map((r) => h("option", { value: r }, r)));
  const tail = h("input", { type: "text", maxlength: 255, placeholder: "name@example.com" });
  const out = h("p", { class: "notice", hidden: true });
  const create = h("button", { class: "primary", type: "submit" }, "Invite");
  return h("div", {}, h("h2", {}, "People"),
    table([
      { label: "User", key: "username" },
      { label: "Role", key: "role" },
      { label: "Second factor", render: (u) => (u.passkeys || u.totp_enabled) ? "yes" : "not yet" },
      { label: "Tailnet login", render: (u) => h("span", { class: "mono small" }, u.tailnet_login || "-") },
      { label: "", render: (u) => h("button", { class: "small", onclick: (e) => act(e.currentTarget, async () => {
        await put(`/api/users/${u.id}`, { disabled: !u.disabled }); go("#/security"); }, "Saved.") }, u.disabled ? "Enable" : "Disable") },
    ], users),
    h("form", { class: "plate", onsubmit: (e) => { e.preventDefault(); act(create, async () => {
      const r = await post("/api/users", { username: uname.value, role: role.value, tailnet_login: tail.value });
      out.textContent = `Initial password for ${r.username} (shown once, pass it on privately): ${r.initial_password}`;
      out.hidden = false;
    }); } }, h("h3", {}, "Invite a person"), field("Username", uname), field("Role", role),
      field("Tailscale login", tail, "The login of their device on the tailnet. Required when tailnet identity binding is on."),
      h("div", { class: "actions" }, create), out));
}

export function totpPanel(me, onEnabled) {
  const box = h("div", { class: "plate" });
  const paint = (enabled) => {
    fill(box, h("h3", {}, "Two-factor sign-in"));
    if (enabled) {
      const pw = h("input", { type: "password", autocomplete: "current-password" });
      const code = h("input", { type: "text", inputmode: "numeric", autocomplete: "one-time-code", maxlength: 8 });
      const off = h("button", { class: "danger", type: "submit" }, "Turn off");
      add(box, h("p", {}, h("span", { class: "status" }, lamp("succeeded"), "On. Sign-in asks for a code from your authenticator app.")),
        h("details", {}, h("summary", {}, "Turn off two-factor sign-in"),
          h("form", { onsubmit: (e) => { e.preventDefault(); act(off, async () => {
            await post("/api/auth/totp/disable", { password: pw.value, code: code.value }); if (app.user) app.user.totp_enabled = false; paint(false);
          }, "Two-factor sign-in is off."); } }, field("Password", pw), field("Current code", code), h("div", { class: "actions" }, off))));
      return;
    }
    const pw = h("input", { type: "password", autocomplete: "current-password", required: true });
    const start = h("button", { class: "primary", type: "submit" }, "Set up");
    add(box, h("p", {}, h("span", { class: "status" }, lamp("failed"), "Off. A passkey or an authenticator app is required for every account.")),
      h("form", { onsubmit: (e) => { e.preventDefault(); act(start, async () => {
        const res = await post("/api/auth/totp/setup", { password: pw.value });
        enrol(res);
      }); } }, field("Password", pw), h("div", { class: "actions" }, start)));
  };
  const enrol = (res) => {
    const code = h("input", { type: "text", inputmode: "numeric", autocomplete: "one-time-code", maxlength: 8, required: true });
    const confirm = h("button", { class: "primary", type: "submit" }, "Turn on");
    // The QR code is an SVG produced by the server; it is shown as an image so it cannot run script.
    const qr = h("img", { src: `data:image/svg+xml;base64,${btoa(res.qr_svg)}`, alt: "QR code for your authenticator app", width: 200, height: 200 });
    fill(box, h("h3", {}, "Two-factor sign-in"),
      h("p", {}, "Scan this with an authenticator app (for example Aegis or 2FAS), then enter the 6-digit code it shows."),
      h("div", { class: "qr" }, qr),
      h("details", {}, h("summary", {}, "Cannot scan? Enter the key by hand"), h("p", { class: "mono" }, res.secret)),
      h("form", { onsubmit: (e) => { e.preventDefault(); act(confirm, async () => {
        await post("/api/auth/totp/enable", { code: code.value }); if (app.user) app.user.totp_enabled = true;
        if (onEnabled) onEnabled(); else paint(true);
      }, "Two-factor sign-in is on."); } }, field("Code from the app", code), h("div", { class: "actions" }, confirm)));
  };
  paint(me.totp_enabled);
  return box;
}
