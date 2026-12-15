// Runs inside the page (via Playwright's evaluate). Reads the form; changes nothing except
// tagging each field and button with a data-jah-id attribute so Python can find it again.
(opts) => {
  opts = opts || {};
  const assumeVisible = !!opts.assumeVisible; // for tests in a DOM without layout
  const txt = (s) => (s || "").replace(/\s+/g, " ").trim();
  const byId = (id) => (id ? document.getElementById(id) : null);
  window.__jahCounter = window.__jahCounter || 0;
  const tag = (el) => {
    if (!el.getAttribute("data-jah-id")) el.setAttribute("data-jah-id", "jah-" + (++window.__jahCounter));
    return el.getAttribute("data-jah-id");
  };

  const shown = (el) => {
    if (!el) return false;
    if (el.closest("[hidden]") || el.closest('[aria-hidden="true"]')) return false;
    if (assumeVisible) return true;
    let node = el;
    while (node && node.nodeType === 1) {
      const st = window.getComputedStyle(node);
      if (st.display === "none" || st.visibility === "hidden") return false;
      node = node.parentElement;
    }
    return el.getClientRects().length > 0;
  };

  // Text of an element without the text of form controls (e.g. a select's options) inside it.
  const ownText = (el) => {
    if (!el) return "";
    const clone = el.cloneNode(true);
    clone.querySelectorAll("select, option, input, textarea, script, style, button").forEach((n) => n.remove());
    return txt(clone.textContent);
  };

  const labelOf = (el) => {
    const parts = [];
    const lb = el.getAttribute("aria-labelledby");
    if (lb) parts.push(lb.split(/\s+/).map((id) => ownText(byId(id))).join(" "));
    if (el.labels && el.labels.length) parts.push([...el.labels].map((l) => ownText(l)).join(" "));
    if (!txt(parts.join(" "))) {
      // Fall back to text right around the field, when that wrapper holds only this field.
      let p = el.parentElement;
      for (let hops = 0; p && hops < 3; hops++, p = p.parentElement) {
        const controls = p.querySelectorAll("input:not([type=hidden]), select, textarea, [role=combobox], button[aria-haspopup=listbox]");
        if (controls.length > 1) break;
        const t = ownText(p);
        if (t && t.length <= 200) { parts.push(t); break; }
      }
    }
    return txt(parts.join(" "));
  };

  const groupQuestion = (el, members) => {
    const fs = el.closest("fieldset");
    if (fs) {
      const lg = fs.querySelector("legend");
      if (lg) return ownText(lg);
    }
    const rg = el.closest('[role=radiogroup], [role=group]');
    if (rg) {
      const lb = rg.getAttribute("aria-labelledby");
      if (lb) return lb.split(/\s+/).map((id) => ownText(byId(id))).join(" ");
      if (rg.getAttribute("aria-label")) return txt(rg.getAttribute("aria-label"));
    }
    // Nearest ancestor holding every member: its text minus the members' own labels.
    let p = el.parentElement;
    while (p && !members.every((m) => p.contains(m))) p = p.parentElement;
    if (p) {
      const clone = p.cloneNode(true);
      clone.querySelectorAll("label, input, select, textarea, button, script, style").forEach((n) => n.remove());
      const t = txt(clone.textContent);
      if (t) return t.slice(0, 300);
    }
    return "";
  };

  const required = (el, label) =>
    !!(el.required || el.getAttribute("aria-required") === "true" || /\*\s*$/.test(label || ""));

  const base = (el, kind, section) => {
    const label = labelOf(el);
    return {
      id: tag(el), kind, section,
      tag: el.tagName.toLowerCase(),
      type: (el.getAttribute("type") || "").toLowerCase(),
      name: el.getAttribute("name") || "",
      idAttr: el.id || "",
      label,
      aria: el.getAttribute("aria-label") || "",
      placeholder: el.getAttribute("placeholder") || "",
      autocomplete: el.getAttribute("autocomplete") || "",
      required: required(el, label),
      value: "",
    };
  };

  const SKIP_TYPES = new Set(["hidden", "submit", "button", "reset", "image", "search"]);
  const fields = [], buttons = [];
  const radiosDone = new Set(), checkboxNames = {};
  let section = "";
  let password = false;

  document.querySelectorAll('input[type=checkbox][name]').forEach((c) => {
    checkboxNames[c.name] = (checkboxNames[c.name] || 0) + 1;
  });

  const nodes = document.querySelectorAll(
    'h1, h2, h3, h4, h5, h6, [role=heading], input, select, textarea, [role=combobox], ' +
    'button, [role=button], a[href]'
  );

  for (const el of nodes) {
    const tagName = el.tagName.toLowerCase();
    const role = (el.getAttribute("role") || "").toLowerCase();
    // A fieldset's legend is its question, not a section heading, so it isn't counted here.
    const isHeading = /^h[1-6]$/.test(tagName) || role === "heading";
    if (isHeading) {
      if (shown(el)) { const t = ownText(el); if (t) section = t.slice(0, 120); }
      continue;
    }

    if (tagName === "input") {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      if (type === "password") { if (shown(el)) password = true; continue; }
      if (type === "submit" || type === "button") {
        if (shown(el)) buttons.push({ id: tag(el), text: txt(el.value || el.getAttribute("aria-label")), section, kind: "input" });
        continue;
      }
      if (SKIP_TYPES.has(type) || el.disabled || el.readOnly) continue;
      if (type === "file") {
        const f = base(el, "file", section);
        f.accept = el.getAttribute("accept") || "";
        fields.push(f);
        continue;
      }
      const labelShown = el.labels && [...el.labels].some(shown);
      if (!shown(el) && !labelShown) continue;
      if (type === "radio") {
        const key = el.name || el.id;
        if (radiosDone.has(key)) continue;
        radiosDone.add(key);
        const members = el.name ? [...document.querySelectorAll('input[type=radio]')].filter((r) => r.name === el.name) : [el];
        const f = base(el, "radio", section);
        f.groupLabel = groupQuestion(el, members);
        f.label = f.groupLabel || f.label;
        f.required = members.some((m) => required(m, f.groupLabel));
        f.options = members.map((m) => ({ id: tag(m), text: labelOf(m) || m.value, value: m.value, checked: m.checked }));
        f.value = (members.find((m) => m.checked) || {}).value || "";
        fields.push(f);
        continue;
      }
      if (type === "checkbox") {
        if (el.name && checkboxNames[el.name] > 1) {
          const key = "cb:" + el.name;
          if (radiosDone.has(key)) continue;
          radiosDone.add(key);
          const members = [...document.querySelectorAll('input[type=checkbox]')].filter((c) => c.name === el.name);
          const f = base(el, "checkbox-group", section);
          f.groupLabel = groupQuestion(el, members);
          f.label = f.groupLabel || f.label;
          f.options = members.map((m) => ({ id: tag(m), text: labelOf(m) || m.value, value: m.value, checked: m.checked }));
          fields.push(f);
          continue;
        }
        const f = base(el, "checkbox", section);
        f.value = el.checked ? "checked" : "";
        fields.push(f);
        continue;
      }
      const f = base(el, role === "combobox" ? "combobox" : "text", section);
      f.value = el.value || "";
      fields.push(f);
      continue;
    }

    if (tagName === "select") {
      if (el.disabled || !shown(el)) continue;
      const f = base(el, "select", section);
      f.options = [...el.options].map((o) => ({ text: txt(o.textContent), value: o.value }));
      const sel = el.options[el.selectedIndex];
      f.value = sel && sel.value && !/^(select|choose|--)/i.test(txt(sel.textContent)) ? txt(sel.textContent) : "";
      fields.push(f);
      continue;
    }

    if (tagName === "textarea") {
      if (el.disabled || el.readOnly || !shown(el)) continue;
      const f = base(el, "textarea", section);
      f.value = el.value || "";
      fields.push(f);
      continue;
    }

    if (role === "combobox") {
      if (!shown(el)) continue;
      const f = base(el, "combobox", section);
      f.value = ownText(el);
      fields.push(f);
      continue;
    }

    if (tagName === "button" || role === "button" || tagName === "a") {
      if (!shown(el) || el.disabled || el.getAttribute("aria-disabled") === "true") continue;
      if ((el.getAttribute("aria-haspopup") || "").toLowerCase() === "listbox") {
        const f = base(el, "listbox", section);
        const current = txt(el.textContent);
        f.value = /^(select one|select|choose|please select)$/i.test(current) ? "" : current;
        if (!f.label || f.label === current) f.label = txt(el.getAttribute("aria-label")) || f.label;
        fields.push(f);
        continue;
      }
      const t = txt(el.textContent || el.getAttribute("aria-label"));
      if (t && t.length <= 60) buttons.push({ id: tag(el), text: t, section, kind: tagName, type: (el.getAttribute("type") || "").toLowerCase() });
    }
  }

  const body = txt(document.body ? document.body.innerText || document.body.textContent : "").toLowerCase();
  const captcha = !!document.querySelector(
    'iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], iframe[src*="challenges.cloudflare"], ' +
    'iframe[title*="captcha" i], .g-recaptcha, .h-captcha, .cf-turnstile, #px-captcha'
  ) || /verify (that )?you are (a )?human|i'?m not a robot|press (&|and) hold/.test(body);

  const heading = document.querySelector("h1, h2");
  return {
    url: location.href,
    title: document.title,
    heading: heading ? ownText(heading).slice(0, 120) : "",
    fields, buttons,
    flags: { captcha, password },
  };
}
