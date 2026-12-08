// Binge Stats front-end glue. Alpine components and htmx config only.

// Progress bar that keeps moving between 3 s refreshes. The server says where
// playback was at `observedAt` (server clock); we add the time since, using
// the server's `now` from the partial so client clock skew doesn't matter.
document.addEventListener("alpine:init", () => {
  window.Alpine.data("progress", (offset, duration, state, observedAt) => ({
    pct: duration ? Math.min(100, (offset / duration) * 100) : 0,
    label: "",
    timer: null,
    init() {
      const host = this.$el.closest("[data-server-now]");
      const serverNow = host ? Number(host.dataset.serverNow) : observedAt;
      const loadedAt = Date.now() / 1000;
      const tick = () => {
        let pos = offset;
        if (state === "playing") pos += serverNow - observedAt + (Date.now() / 1000 - loadedAt);
        if (duration) pos = Math.min(pos, duration);
        this.pct = duration ? (pos / duration) * 100 : 0;
        this.label = fmt(pos);
      };
      tick();
      if (state === "playing") this.timer = setInterval(tick, 1000);
    },
    destroy() { clearInterval(this.timer); },
  }));

  window.Alpine.data("toast", () => ({
    show: true,
    init() { setTimeout(() => { this.show = false; setTimeout(() => this.$el.remove(), 300); }, 4000); },
  }));
});

function fmt(s) {
  s = Math.max(0, Math.floor(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const mm = h ? String(m).padStart(2, "0") : String(m);
  return (h ? h + ":" : "") + mm + ":" + String(sec).padStart(2, "0");
}

// Notification rule editor: condition builder + variable inserter.
document.addEventListener("alpine:init", () => {
  window.Alpine.data("ruleEditor", () => {
    const data = JSON.parse(document.getElementById("rule-data").textContent);
    return {
      trigger: data.trigger,
      conditions: data.conditions.map((c) => ({ ...c })),
      fields: data.fields, choices: data.choices, opLabels: data.opLabels, variables: data.variables,
      target: null,
      field(c) {
        return this.fields[this.trigger].find((f) => f.field === c.field) || { ops: [], kind: "str" };
      },
      blank(f) {
        return f.kind === "choice" ? [] : f.kind === "list" ? (this.choices[f.choices][0] || {}).value : f.kind === "int" ? 0 : "";
      },
      addCondition() {
        const f = this.fields[this.trigger][0];
        this.conditions.push({ field: f.field, op: f.ops[0], value: this.blank(f) });
      },
      fieldChanged(c) {
        const f = this.field(c);
        c.op = f.ops[0];
        c.value = this.blank(f);
      },
      toggleChoice(c, v) {
        const vals = Array.isArray(c.value) ? c.value : [];
        c.value = vals.includes(v) ? vals.filter((x) => x !== v) : [...vals, v];
      },
      triggerChanged() {
        const ok = new Set(this.fields[this.trigger].map((f) => f.field));
        this.conditions = this.conditions.filter((c) => ok.has(c.field));
      },
      insert(name) {
        const el = this.target || document.getElementById("body_template");
        const text = "{{ " + name + " }}";
        const at = el.selectionStart ?? el.value.length;
        el.value = el.value.slice(0, at) + text + el.value.slice(el.selectionEnd ?? at);
        el.focus();
        el.selectionStart = el.selectionEnd = at + text.length;
        el.dispatchEvent(new Event("input", { bubbles: true }));
      },
    };
  });
});

// Filter forms marked data-tidy-query leave out empty fields (and defaults named in the
// attribute, e.g. "sort=recent"), so the address bar and bookmarks stay short.
document.addEventListener("htmx:configRequest", (e) => {
  const form = e.detail.elt;
  if (!form.matches || !form.matches("form[data-tidy-query]")) return;
  const defaults = new Set((form.dataset.tidyQuery || "").split(" ").filter(Boolean));
  const p = e.detail.formData;
  for (const k of [...new Set(p.keys())]) {
    const keep = p.getAll(k).filter((v) => v !== "" && !defaults.has(`${k}=${v}`));
    p.delete(k);
    keep.forEach((v) => p.append(k, v));
  }
});

// Collapsible sections (macros/media.html `collapsible`): details[data-section] keep their open or
// closed state when htmx swaps the page around them (a pin reloads the calendar, a month step
// swaps its section), and those with data-remember keep it across visits too.
const sectionState = {};
function sectionSaved(d) {
  const k = d.dataset.section;
  if (k in sectionState) return sectionState[k];
  if (!d.hasAttribute("data-remember")) return undefined;
  try {
    const v = localStorage.getItem("section:" + k);
    return v === null ? undefined : v === "1";
  } catch (_) {
    return undefined;
  }
}
function restoreSections() {
  document.querySelectorAll("details[data-section]").forEach((d) => {
    const v = sectionSaved(d);
    if (v !== undefined && d.open !== v) d.open = v;
  });
}
document.addEventListener("toggle", (e) => {
  const d = e.target;
  if (!d.matches || !d.matches("details[data-section]")) return;
  sectionState[d.dataset.section] = d.open;
  if (d.hasAttribute("data-remember")) {
    try { localStorage.setItem("section:" + d.dataset.section, d.open ? "1" : "0"); } catch (_) { /* private mode */ }
  }
}, true);
document.addEventListener("DOMContentLoaded", restoreSections);
document.addEventListener("htmx:afterSwap", restoreSections);

// data-confirm on a plain form (or on one of its buttons) asks first, in the inline popover of
// DESIGN-SPEC 7.10, not a browser alert box. The API tokens and Webhooks cards' Revoke, New secret
// and Delete rely on it. Other apps get this from Design Uniformity's js/confirm.js, which Binge's
// updater doesn't copy, so this is the same behaviour on the same .confirm styles. If confirm.js is
// ever loaded (it defines window.duConfirm), it handles the submit and this stands aside.
(() => {
  let open = null;
  function close(answer) {
    if (!open) return;
    const o = open;
    open = null;
    o.pop.remove();
    o.button.setAttribute("aria-expanded", "false");
    document.removeEventListener("keydown", onKey);
    document.removeEventListener("click", onOutside, true);
    o.button.focus({ preventScroll: true });
    if (answer) o.yes();
  }
  function onKey(e) { if (e.key === "Escape") close(false); }
  function onOutside(e) { if (open && !open.wrap.contains(e.target)) close(false); }

  function ask(button, question, yesLabel, yes) {
    close(false);
    let wrap = button.parentNode;
    if (!wrap.classList.contains("confirm-wrap")) {
      wrap = document.createElement("span");
      wrap.className = "confirm-wrap";
      button.parentNode.insertBefore(wrap, button);
      wrap.appendChild(button);
    }
    const pop = document.createElement("span");
    pop.className = "confirm";
    pop.setAttribute("role", "dialog");
    const text = document.createElement("span");
    text.className = "block";
    text.textContent = question;
    const actions = document.createElement("span");
    actions.className = "confirm-actions";
    const no = document.createElement("button");
    no.type = "button";
    no.className = "btn-ghost";
    no.textContent = "Cancel";
    const go = document.createElement("button");
    go.type = "button";
    go.className = "btn-danger";
    go.textContent = yesLabel || button.textContent.trim() || "Yes";
    no.addEventListener("click", () => close(false));
    go.addEventListener("click", () => close(true));
    actions.append(no, go);
    pop.append(text, actions);
    wrap.appendChild(pop);
    button.setAttribute("aria-expanded", "true");
    open = { pop, button, wrap, yes };
    document.addEventListener("keydown", onKey);
    document.addEventListener("click", onOutside, true);
    go.focus();
  }

  document.addEventListener("submit", (e) => {
    if (window.duConfirm) return;
    const form = e.target;
    const button = e.submitter || form.querySelector("button[type=submit], button:not([type]), input[type=submit]");
    const question = (button && button.dataset.confirm) || form.dataset.confirm;
    if (!question) return;
    if (form.dataset.confirmed) { delete form.dataset.confirmed; return; }
    e.preventDefault();
    if (!button) return;
    ask(button, question, button.dataset.confirmYes || form.dataset.confirmYes, () => {
      form.dataset.confirmed = "1";
      if (form.requestSubmit) form.requestSubmit(button.form === form && button.type === "submit" ? button : undefined);
      else form.submit();
    });
  }, true);
})();
