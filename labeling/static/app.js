// Gold labelling client. Document text is untrusted: it is only ever set via
// textContent, never innerHTML. Target markers <t>...</t> are split out safely.
const $ = (id) => document.getElementById(id);
const KEYS = "123456789abcdefghijklmnopqr";
const state = { task: null, item: null, label: null, busy: false };

function el(tag, attrs = {}, text) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v; else node.setAttribute(k, v);
  }
  if (text !== undefined) node.textContent = text;
  return node;
}

function setStatus(msg, isError = false) {
  const s = $("status");
  s.textContent = msg;
  s.classList.toggle("error", isError);
}

async function api(path, body) {
  const res = await fetch(path, body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : undefined);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}

function renderMarked(container, text) {
  // split on <t>...</t> markers; everything stays text
  const parts = (text || "").split(/(<t>.*?<\/t>)/gs);
  for (const part of parts) {
    const m = part.match(/^<t>(.*)<\/t>$/s);
    if (m) container.appendChild(el("mark", { class: "target" }, m[1]));
    else if (part) container.appendChild(document.createTextNode(part));
  }
}

function renderProgress(p) {
  const pct = p.prelabel_seen ? Math.round((100 * p.prelabel_accepted) / p.prelabel_seen) : null;
  $("progress").textContent =
    `${p.labelled} of ${p.total} labelled · ${p.skipped} skipped · ${p.remaining} left` +
    (pct === null ? "" : ` · suggestion accepted ${pct}% (n=${p.prelabel_seen})`);
}

function renderDoc(item) {
  const doc = $("doc");
  doc.replaceChildren();
  if (!item) {
    doc.appendChild(el("p", { class: "empty" }, "This queue is done. Every item has a decision. Switch task above, or close the tab."));
    return;
  }
  const meta = el("div", { class: "meta" });
  if (item.symbol) meta.appendChild(el("span", { class: "symbol" }, item.symbol));
  meta.appendChild(el("span", {}, (item.source || "").replace(/_/g, " ")));
  if (item.category) meta.appendChild(el("span", {}, item.category));
  if (item.published_ist) meta.appendChild(el("span", {}, `${item.published_ist} IST`));
  meta.appendChild(el("span", {}, `split: ${item.split}`));
  doc.appendChild(meta);
  doc.appendChild(el("h1", { id: "doc-title" }, item.title));
  const body = el("pre", { class: "body" });
  renderMarked(body, item.text);
  doc.appendChild(body);
}

function fieldEditor(fields) {
  const wrap = el("div", { class: "fields" });
  wrap.appendChild(el("h2", {}, "Fields (edit or clear)"));
  for (const [name, val] of Object.entries(fields)) {
    const lab = el("label");
    lab.appendChild(document.createTextNode(name.replace(/_/g, " ")));
    const isObj = val && typeof val === "object";
    const row = el("div", { class: isObj && "unit" in val ? "row" : "" });
    const input = el("input", { type: "text", "data-field": name, value: isObj ? (val.value ?? "") : (val ?? "") });
    row.appendChild(input);
    if (isObj && "unit" in val) {
      const sel = el("select", { "data-unit": name, "aria-label": `${name} unit` });
      for (const u of ["rupees", "thousand", "lakh", "million", "crore", "billion"]) {
        const o = el("option", { value: u }, u);
        if (u === val.unit) o.selected = true;
        sel.appendChild(o);
      }
      row.appendChild(sel);
    }
    lab.appendChild(row);
    if (isObj && val.quote) lab.appendChild(el("span", { class: "quote" }, `“${val.quote}”`));
    wrap.appendChild(lab);
  }
  return wrap;
}

function collectFields() {
  const out = {};
  const prior = state.item.fields || {};
  document.querySelectorAll("[data-field]").forEach((input) => {
    const name = input.dataset.field;
    const raw = input.value.trim();
    const before = prior[name];
    if (!raw) { out[name] = null; return; }
    if (before && typeof before === "object") {
      const unitSel = document.querySelector(`[data-unit="${name}"]`);
      const num = Number(raw.replace(/,/g, ""));
      out[name] = { ...before, value: Number.isFinite(num) && "unit" in before ? num : raw };
      if (unitSel) out[name].unit = unitSel.value;
    } else {
      out[name] = raw;
    }
  });
  return out;
}

function renderPanel(item) {
  const body = $("panel-body");
  body.replaceChildren();
  state.label = null;
  $("confirm").disabled = true;
  if (!item) return;
  if (item.instructions) body.appendChild(el("p", { class: "context" }, item.instructions));
  const ctx = el("p", { class: "context" });
  if (item.context) ctx.appendChild(document.createTextNode(item.context));
  if (item.target) { ctx.appendChild(document.createTextNode("Sentiment toward ")); ctx.appendChild(el("strong", {}, item.target)); }
  if (item.rule_label !== undefined) {
    ctx.appendChild(document.createTextNode(item.rule_label ? "Rules said " : "Rules could not type this filing"));
    if (item.rule_label) ctx.appendChild(el("strong", {}, item.rule_label));
  }
  if (item.prelabel_evidence) ctx.appendChild(document.createTextNode(` · LLM evidence: “${item.prelabel_evidence}”`));
  body.appendChild(ctx);

  body.appendChild(el("h2", {}, item.question || (item.target ? "Sentiment" : "Event type")));
  const opts = el("div", { class: item.options.length <= 4 ? "options single" : "options", role: "group" });
  item.options.forEach((opt, i) => {
    const b = el("button", { type: "button", class: "option", "aria-pressed": "false", "data-label": opt });
    b.appendChild(el("span", { class: "key" }, KEYS[i] || ""));
    b.appendChild(document.createTextNode(opt.replace(/_/g, " ")));
    if (opt === item.prelabel) b.appendChild(el("span", { class: "suggested" }, "suggested"));
    b.addEventListener("click", () => choose(opt));
    opts.appendChild(b);
  });
  body.appendChild(opts);
  if (item.fields) body.appendChild(fieldEditor(item.fields));
  if (item.prelabel) choose(item.prelabel);
}

function choose(label) {
  state.label = label;
  document.querySelectorAll(".option").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.label === label)));
  $("confirm").disabled = !label;
}

function show(data) {
  state.item = data.item;
  renderDoc(data.item);
  renderPanel(data.item);
  renderProgress(data.progress);
}

async function load(task) {
  state.task = task;
  document.querySelectorAll(".tasks button").forEach((b) => b.setAttribute("aria-current", String(b.dataset.task === task)));
  try { show(await api(`/api/next?task=${encodeURIComponent(task)}`)); setStatus(""); }
  catch (e) { setStatus(e.message, true); }
}

async function submit(skipped) {
  if (state.busy || !state.item || (!skipped && !state.label)) return;
  state.busy = true; $("confirm").disabled = true;
  try {
    const data = await api("/api/decision", {
      task: state.task, item_id: state.item.item_id, label: skipped ? null : state.label,
      fields: !skipped && state.item.fields ? collectFields() : null, skipped,
    });
    setStatus(skipped ? "Skipped." : `Saved “${state.label.replace(/_/g, " ")}”.`);
    show(data);
  } catch (e) { setStatus(e.message, true); $("confirm").disabled = !state.label; }
  finally { state.busy = false; }
}

async function undoLast() {
  if (state.busy) return;
  state.busy = true;
  try { const data = await api("/api/undo", { task: state.task }); show(data); setStatus("Last decision removed. Label it again."); }
  catch (e) { setStatus(e.message, true); }
  finally { state.busy = false; }
}

document.addEventListener("keydown", (e) => {
  if (e.target.matches("input, select, textarea")) { if (e.key === "Enter") { e.preventDefault(); submit(false); } return; }
  if (e.key === "Enter") { e.preventDefault(); submit(false); return; }
  if (e.key === "s" || e.key === "S") { submit(true); return; }
  if (e.key === "u" || e.key === "U") { undoLast(); return; }
  const idx = KEYS.indexOf(e.key.toLowerCase());
  if (state.item && idx >= 0 && idx < state.item.options.length) choose(state.item.options[idx]);
});
$("confirm").addEventListener("click", () => submit(false));
$("skip").addEventListener("click", () => submit(true));
$("undo").addEventListener("click", undoLast);

(async function init() {
  try {
    const tasks = await api("/api/tasks");
    const nav = $("tasks");
    if (!tasks.length) {
      $("doc").replaceChildren(el("p", { class: "empty" },
        "No gold queues yet. Build one with: python -m pipeline.cli build-gold-queue --task events"));
      return;
    }
    for (const t of tasks) {
      const b = el("button", { type: "button", "data-task": t.task }, `${t.task} · ${t.remaining} left`);
      b.addEventListener("click", () => load(t.task));
      nav.appendChild(b);
    }
    load(tasks.find((t) => t.remaining > 0)?.task || tasks[0].task);
  } catch (e) { setStatus(e.message, true); }
})();
