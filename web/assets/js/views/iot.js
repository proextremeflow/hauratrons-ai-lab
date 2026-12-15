// IoT Devices: an inventory only. The platform does not connect to or control any device.
import { get, post, put, del } from "../api.js";
import { h, clear, field, when, act, table, add, fill } from "../dom.js";
import { go } from "../app.js";
import { heading } from "./shared.js";

const STATES = { planned: "Planned", lab: "In the lab", active: "Active", retired: "Retired" };

export async function render(view) {
  const devices = await get("/api/devices");
  const editor = h("div", {});
  add(view, 
    heading("IoT Devices", "An inventory of devices and where they sit on your network. This version records devices only; it does not connect to them, send commands or open any port.",
      h("button", { class: "primary", onclick: () => open({}) }, "Add device")),
    table([
      { label: "Device", render: (d) => h("b", {}, d.name) },
      { label: "Type", key: "kind" },
      { label: "Network", key: "network" },
      { label: "Address", render: (d) => h("span", { class: "mono" }, d.address || "–") },
      { label: "State", render: (d) => STATES[d.status] || d.status },
      { label: "Added", render: (d) => when(d.created_at) },
    ], devices, (d) => open(d)) || h("p", { class: "empty" }, "No devices recorded. Add the workstation, the VPS and lab hardware to keep one map of the setup."),
    editor);

  function open(d) {
    const name = h("input", { type: "text", value: d.name || "", maxlength: 100 });
    const kind = h("input", { type: "text", value: d.kind || "", maxlength: 48, placeholder: "Workstation, sensor, router…" });
    const network = h("input", { type: "text", value: d.network || "", maxlength: 64, placeholder: "Tailscale, home LAN, lab VLAN…" });
    const address = h("input", { type: "text", value: d.address || "", maxlength: 128 });
    const state = h("select", {}, Object.entries(STATES).map(([k, v]) => h("option", { value: k, selected: k === (d.status || "planned") }, v)));
    const notes = h("textarea", { rows: 4 }, d.notes || "");
    const save = h("button", { class: "primary", type: "submit" }, "Save device");
    fill(editor, h("form", { class: "plate", onsubmit: (e) => { e.preventDefault(); act(save, async () => {
      const body = { name: name.value, kind: kind.value, network: network.value, address: address.value, status: state.value, notes: notes.value };
      if (d.id) await put(`/api/devices/${d.id}`, body); else await post("/api/devices", body);
      go("#/iot");
    }, "Device saved."); } },
    h("h2", {}, d.id ? d.name : "New device"),
    h("div", { class: "grid two" }, field("Name", name), field("Type", kind), field("Network", network), field("Address", address), field("State", state)),
    field("Notes", notes, "No passwords or keys here."),
    h("div", { class: "actions" }, save,
      d.id ? h("button", { type: "button", class: "danger", onclick: (e) => { if (confirm(`Remove ${d.name} from the inventory?`)) act(e.currentTarget, async () => { await del(`/api/devices/${d.id}`); go("#/iot"); }, "Device removed."); } }, "Remove") : null,
      h("button", { type: "button", class: "quiet", onclick: () => clear(editor) }, "Close"))));
    editor.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}
