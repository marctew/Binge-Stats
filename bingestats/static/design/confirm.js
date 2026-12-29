/* Design Uniformity: inline confirm (spec 7.10), with no framework, and menus.
 *
 * Plain forms: put data-confirm on the form (or on one of its buttons).
 *   <form method="post" data-confirm="Reboot the Pi? Its screens go dark for a minute.">
 *     <button>Reboot</button>
 *   </form>
 * Submitting opens the popover next to the button that was pressed. The danger button says what
 * the submit button says, or data-confirm-yes. For something that isn't destructive, data-confirm-tone="plain" makes it
 * the ordinary main button.
 *
 * Script: await duConfirm(button, question, yes) resolves true for yes, false for Cancel, Escape
 * or a click outside; a fourth argument, "plain", is data-confirm-tone. Use it in place of window.confirm() in click handlers.
 *   if (!(await duConfirm(b, "Delete this for good?", "Delete"))) return;
 *
 * The popover floats over the page (position: fixed), above the button, or below it when there's no room above,
 * so a scrolling table or card never clips it or gains a scrollbar. duPlace(pop, button) does the placing; the
 * Alpine confirm_button macro and design-card.js call it too.
 *
 * Menus: <details class="menu-wrap" data-du-menu><summary class="btn-icon" aria-label="More">…</summary>
 * <div class="menu">…</div></details>. It opens below its button, or above when there's no room, over whatever would
 * clip it. One is open at a time. It closes on choosing an item, a tap outside or Escape. A question asked from an
 * item shows beside the menu's button once the menu has closed. class="menu left" lines it up with its button's left. The phone's More (.nav-more) takes it too.
 *
 * Two more small things for plain pages, with no inline handlers, so a strict Content-Security-Policy is fine:
 *   <input readonly value="…"> <button type="button" data-copy>Copy</button>
 * copies the field beside it, over plain http too, and says Copied. data-copy="#id" names another field.
 * A read-only field with a Copy button selects itself when it's tapped. And data-shown-once, on a secret shown
 * straight after a form made it, stops a reload sending that form again: it goes back to the page the form was on.
 *
 * Load it once per page: <script src="/static/design/confirm.js" defer></script>
 */
(function () {
  var open = null;
  var GAP = 8, EDGE = 8;

  // Put a .confirm popover above its button (below if it doesn't fit), kept inside the viewport.
  function place(pop, button) {
    if (!pop || !button) return;
    pop.classList.add("is-placed");
    var r = button.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = window.innerHeight;
    var w = pop.offsetWidth, h = pop.offsetHeight;
    var top = r.top - h - GAP;
    if (top < EDGE) top = Math.min(r.bottom + GAP, vh - h - EDGE);
    var left = pop.classList.contains("left") ? r.left : r.right - w;
    left = Math.max(EDGE, Math.min(left, vw - w - EDGE));
    pop.style.top = Math.max(EDGE, top) + "px";
    pop.style.left = left + "px";
  }
  window.duPlace = place;

  // While a popover is open, keep it with its button as the page or a table scrolls; close it once the button
  // has scrolled out of sight.
  function follow() {
    document.querySelectorAll(".confirm.is-placed").forEach(function (pop) {
      var mine = open && open.pop === pop && open.beside;                        // asked from a menu: the menu's button
      var button = mine || (pop.parentNode && pop.parentNode.querySelector("button"));   // or the wrap's first button
      if (!button || getComputedStyle(pop).display === "none") return;
      var r = button.getBoundingClientRect();
      if (r.bottom < 0 || r.top > window.innerHeight) {
        if (open && open.pop === pop) close(false);
        return;
      }
      place(pop, button);
    });
    menus(true).forEach(function (d) {
      var r = d.querySelector("summary").getBoundingClientRect();
      if (r.bottom < 0 || r.top > window.innerHeight) d.open = false;
      else placeMenu(d);
    });
  }
  window.addEventListener("scroll", function (e) {
    if (!(e.target.closest && e.target.closest("[data-du-menu] > .menu"))) follow();     // not a long menu's own scrolling
  }, true);
  window.addEventListener("resize", follow);

  function close(answer) {
    if (!open) return;
    var o = open;
    open = null;
    o.pop.remove();
    if (!o.beside) o.button.setAttribute("aria-expanded", "false");
    document.removeEventListener("keydown", onKey);
    document.removeEventListener("click", onOutside, true);
    (o.beside || o.button).focus({ preventScroll: true });
    o.done(!!answer);
  }
  function onKey(e) { if (e.key === "Escape") close(false); }
  function onOutside(e) { if (open && !open.wrap.contains(e.target)) close(false); }

  function popover(button, question, yes, done, tone) {
    close(false);
    var menu = button.closest("[data-du-menu]"), beside = menu && menu.querySelector("summary");
    if (menu) menu.open = false;
    var wrap = button.parentNode;
    if (beside) wrap = menu.closest("dialog") || document.body;
    else if (!wrap.classList || !wrap.classList.contains("confirm-wrap")) {
      wrap = document.createElement("span");
      wrap.className = "confirm-wrap";
      button.parentNode.insertBefore(wrap, button);
      wrap.appendChild(button);
    }
    var pop = document.createElement("span");
    pop.className = "confirm";
    pop.setAttribute("role", "dialog");
    pop.innerHTML = '<span style="display:block"></span><span class="confirm-actions">' +
      '<button type="button" class="btn btn-ghost">Cancel</button><button type="button" class="btn"></button></span>';
    pop.firstChild.textContent = question;
    var buttons = pop.querySelectorAll("button");
    buttons[1].classList.add(tone === "plain" ? "btn-primary" : "btn-danger");
    buttons[1].textContent = yes || (button.textContent || "").trim() || "Yes";
    buttons[0].addEventListener("click", function () { close(false); });
    buttons[1].addEventListener("click", function () { close(true); });
    wrap.appendChild(pop);
    place(pop, beside || button);
    if (!beside) button.setAttribute("aria-expanded", "true");
    open = { pop: pop, button: button, beside: beside, wrap: beside ? pop : wrap, done: done };
    document.addEventListener("keydown", onKey);
    document.addEventListener("click", onOutside, true);
    buttons[1].focus();
  }

  window.duConfirm = function (button, question, yes, tone) {
    return new Promise(function (resolve) { popover(button, question, yes, resolve, tone); });
  };

  document.addEventListener("submit", function (e) {
    var form = e.target;
    var button = e.submitter || form.querySelector("button[type=submit], button:not([type]), input[type=submit]");
    var question = (button && button.dataset.confirm) || form.dataset.confirm;
    if (!question) return;
    if (form.dataset.confirmed) { delete form.dataset.confirmed; return; }
    e.preventDefault();
    if (!button) return;
    popover(button, question, button.dataset.confirmYes || form.dataset.confirmYes, function (yes) {
      if (!yes) return;
      form.dataset.confirmed = "1";
      if (form.requestSubmit) form.requestSubmit(button.form === form && button.type === "submit" ? button : undefined);
      else form.submit();
    }, button.dataset.confirmTone || form.dataset.confirmTone);
  }, true);

  function menus(floating) {
    return document.querySelectorAll("[data-du-menu][open]" + (floating ? ":not(.nav-more)" : ""));
  }
  function placeMenu(d) {
    var menu = d.querySelector(".menu"), button = d.querySelector("summary");
    if (!menu || !button) return;
    menu.classList.add("is-floating");
    var bar = document.querySelector(".bottom-nav"), bottom = window.innerHeight;
    if (bar && !bar.contains(d) && bar.offsetHeight) bottom = Math.min(bottom, bar.getBoundingClientRect().top);
    menu.style.maxHeight = bottom - 2 * EDGE + "px";
    var r = button.getBoundingClientRect(), vw = document.documentElement.clientWidth;
    var w = menu.offsetWidth, h = menu.offsetHeight, top = r.bottom + 4;
    if (top + h > bottom - EDGE) top = Math.max(EDGE, Math.min(r.top - 4 - h, bottom - EDGE - h));
    var left = Math.max(EDGE, Math.min(menu.classList.contains("left") ? r.left : r.right - w, vw - w - EDGE));
    menu.style.top = top + "px";
    menu.style.left = left + "px";
    var at = menu.getBoundingClientRect();        // a blurred bar or a transform moves where "fixed" counts from
    if (Math.abs(at.top - top) > 1) menu.style.top = 2 * top - at.top + "px";
    if (Math.abs(at.left - left) > 1) menu.style.left = 2 * left - at.left + "px";
  }
  document.addEventListener("toggle", function (e) {
    var d = e.target;
    if (!d.open || !d.matches || !d.matches("[data-du-menu]")) return;
    menus().forEach(function (other) { if (other !== d) other.open = false; });
    if (!d.matches(".nav-more")) placeMenu(d);
  }, true);
  document.addEventListener("click", function (e) {
    menus().forEach(function (d) {
      if (!d.contains(e.target) || e.target.closest(".menu-item")) d.open = false;
    });
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    menus().forEach(function (d) { d.open = false; d.querySelector("summary").focus({ preventScroll: true }); });
  });

  function copyField(button) {
    if (button.dataset.copy) return document.querySelector(button.dataset.copy);
    return button.parentNode.querySelector("input, textarea");
  }
  // navigator.clipboard is only there on https and localhost, and an app at home is often plain http.
  function copyOld(field, button) {
    field.focus({ preventScroll: true });
    field.setSelectionRange(0, field.value.length);
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { /* left selected, to copy by hand */ }
    if (ok) button.focus({ preventScroll: true });
    return ok;
  }
  document.addEventListener("click", function (e) {
    var button = e.target.closest && e.target.closest("[data-copy]");
    var field = button && copyField(button);
    if (!field) return;
    var label = button.dataset.copyLabel || (button.dataset.copyLabel = button.textContent);
    function say(ok) {
      button.textContent = ok ? "Copied" : "Selected: copy it yourself";
      clearTimeout(button.duCopy);
      button.duCopy = setTimeout(function () { button.textContent = label; }, 2500);
    }
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(field.value).then(function () { say(true); }, function () { say(copyOld(field, button)); });
    } else say(copyOld(field, button));
  });
  document.addEventListener("focusin", function (e) {
    var t = e.target;
    if (t.readOnly && t.select && t.parentNode.querySelector("[data-copy]")) t.select();
  });

  // Replacing the address turns the page a form's POST made into an ordinary one, so a reload is a plain GET.
  document.querySelectorAll("[data-shown-once]").forEach(function (el) {
    var from = location;
    try { if (document.referrer && new URL(document.referrer).origin === location.origin) from = new URL(document.referrer); } catch (e) { /* stay */ }
    var card = el.closest("[id]");
    history.replaceState(null, "", from.pathname + from.search + (card ? "#" + card.id : ""));
  });
})();
