// Knowledge Base: reference notes that agents receive as project context.
import { get, post, put, del } from "../api.js";
import { h, clear, field, when, act, table, add, fill } from "../dom.js";
import { go } from "../app.js";
import { heading } from "./shared.js";

export async function render(view) {
  const [docs, projects] = await Promise.all([get("/api/knowledge"), get("/api/projects")]);
  const editor = h("div", {});
  const projectName = (id) => projects.find((p) => p.id === id)?.name || "All projects";

  add(view, 
    heading("Knowledge Base", "Standards, decisions and constraints the agents must follow. Notes marked for prompts are given to the requirements, creative, architecture and implementation agents of jobs in their scope, so keep them short and factual.",
      h("button", { class: "primary", onclick: () => open({}) }, "New note")),
    h("div", { class: "notice" }, h("p", {}, "Do not store passwords, API keys or personal data here: note text is sent to the model providers you configure.")),
    table([
      { label: "Note", render: (d) => h("b", {}, d.title) },
      { label: "Scope", render: (d) => projectName(d.project_id) },
      { label: "In prompts", render: (d) => d.use_in_prompts ? "yes" : "no" },
      { label: "Length", num: true, render: (d) => `${d.chars.toLocaleString()} chars` },
      { label: "Updated", render: (d) => when(d.updated_at) },
    ], docs, (d) => open(d)) || h("p", { class: "empty" }, "No notes yet. Add the coding standards or security rules you want every agent to follow."),
    editor);

  function open(d) {
    const title = h("input", { type: "text", value: d.title || "", maxlength: 200 });
    const scope = h("select", {}, h("option", { value: "" }, "All projects"),
      projects.map((p) => h("option", { value: p.id, selected: p.id === d.project_id }, p.name)));
    const text = h("textarea", { rows: 14 }, d.body || "");
    const inPrompts = h("input", { type: "checkbox", checked: d.use_in_prompts ?? true });
    const save = h("button", { class: "primary", type: "submit" }, "Save note");
    fill(editor, h("form", { class: "plate", onsubmit: (e) => { e.preventDefault(); act(save, async () => {
      const body = { title: title.value, body: text.value, project_id: scope.value ? Number(scope.value) : null, use_in_prompts: inPrompts.checked };
      if (d.id) await put(`/api/knowledge/${d.id}`, body); else await post("/api/knowledge", body);
      go("#/knowledge");
    }, "Note saved."); } },
    h("h2", {}, d.id ? "Edit note" : "New note"),
    h("div", { class: "grid two" }, field("Title", title), field("Scope", scope)),
    field("Text", text, "Plain text or Markdown. Agents receive at most 8,000 characters of notes in total; project notes come first, then the newest."),
    h("label", { class: "check" }, inPrompts, " Add to agent prompts"),
    h("div", { class: "actions" }, save,
      d.id ? h("button", { type: "button", class: "danger", onclick: (e) => { if (confirm(`Delete "${d.title}"?`)) act(e.currentTarget, async () => { await del(`/api/knowledge/${d.id}`); go("#/knowledge"); }, "Note deleted."); } }, "Delete") : null,
      h("button", { type: "button", class: "quiet", onclick: () => clear(editor) }, "Close"))));
    editor.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}
