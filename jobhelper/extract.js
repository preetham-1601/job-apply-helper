// Runs inside the page (via Playwright's evaluate). Reads the form; changes nothing except
// tagging each field and button with a data-jah-id attribute so Python can find it again.
(opts) => {
  opts = opts || {};
  const assumeVisible = !!opts.assumeVisible; // for tests in a DOM without layout
  const txt = (s) => (s || "").replace(/\s+/g, " ").trim();
  const byId = (id, from) => {
    if (!id) return null;
    const r = from && from.getRootNode ? from.getRootNode() : null;
    return (r && r.getElementById ? r.getElementById(id) : null) || document.getElementById(id);
  };
  // All elements matching a selector in document order, looking inside open shadow roots too
  // (SmartRecruiters and other web-component forms keep their inputs there).
  const deepAll = (selector, root) => {
    const out = [];
    const walk = (node) => {
      for (const el of node.children || []) {
        if (el.matches(selector)) out.push(el);
        if (el.shadowRoot) walk(el.shadowRoot);
        walk(el);
      }
    };
    walk(root || document);
    return out;
  };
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
      node = node.parentElement || (node.getRootNode && node.getRootNode().host) || null;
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
    if (lb) parts.push(lb.split(/\s+/).map((id) => ownText(byId(id, el))).join(" "));
    if (el.labels && el.labels.length) parts.push([...el.labels].map((l) => ownText(l)).join(" "));
    if (!txt(parts.join(" "))) {
      // Fall back to text right around the field, when that wrapper holds only this field.
      let p = el.parentElement;
      for (let hops = 0; p && hops < 3; hops++, p = p.parentElement) {
        const controls = p.querySelectorAll("input:not([type=hidden]), select, textarea, [role=combobox], [aria-haspopup=listbox]");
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
      if (lb) return lb.split(/\s+/).map((id) => ownText(byId(id, el))).join(" ");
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

  // Workday's search-style dropdown: a plain-looking input whose real value is the "pills" beside it.
  const promptBox = (el) => el.getAttribute("data-uxi-widget-type") === "selectinput" ||
    !!el.closest("[data-automation-id=multiSelectContainer]");
  const pillsOf = (el) => {
    const box = el.closest("[data-automation-id=multiSelectContainer]") || el.parentElement;
    return box ? [...box.querySelectorAll("[data-automation-id=selectedItem]")].map((n) => txt(n.textContent)).join(", ") : "";
  };
  // Text only a closed, unanswered dropdown shows. Used to spot "Select one" menus with no ARIA at all.
  const SELECT_ONE = /^(select one|select an option|select\.\.\.|select…|choose one|choose an option|please select|-+ ?select ?-+)( ?\*| required)?$/i;
  // A dropdown's question is often only in its fieldset's legend (Workday questionnaires). Without it a
  // sponsorship or demographic dropdown would look unlabelled.
  const withLegend = (f, el) => {
    const fs = el.closest("fieldset");
    const lg = fs && fs.querySelector("legend");
    if (lg) f.groupLabel = ownText(lg);
    if (f.groupLabel && (!f.label || /^(select|choose|please select)\b/i.test(f.label))) f.label = f.groupLabel;
    f.required = f.required || /\*\s*$/.test(f.groupLabel || "") || /\brequired$/i.test(f.aria || "");
    return f;
  };

  const PLACEHOLDER_TEXT = /^(select( one| an? option)?|choose( one)?|please select|search|type to search|--.*|none selected|0 items? selected)\.{0,3}$/i;
  // The value a custom dropdown (react-select, Workday prompt, MUI...) is showing, or "".
  const shownValue = (el, label) => {
    if (el.value && el.tagName.toLowerCase() === "input" && el.value.trim()) return txt(el.value);
    let p = el.parentElement;
    for (let hops = 0; p && hops < 4; hops++, p = p.parentElement) {
      const controls = p.querySelectorAll("input:not([type=hidden]), select, textarea, [role=combobox], [aria-haspopup=listbox]");
      if (controls.length > 1) break;
      const clone = p.cloneNode(true);
      clone.querySelectorAll("label, legend, script, style, input, textarea, select, option, [role=listbox], [role=option], [class*=error i], [data-automation-id*=error]").forEach((n) => n.remove());
      let t = txt(clone.textContent);
      if (label) t = txt(t.split(label).join(" "));
      t = txt(t.replace(/\*/g, " "));
      if (t && !PLACEHOLDER_TEXT.test(t) && t.length <= 200) return t;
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

  const nodes = deepAll(
    'h1, h2, h3, h4, h5, h6, [role=heading], input, select, textarea, [role=combobox], ' +
    '[aria-haspopup=listbox], [role=radio], [role=checkbox], [role=switch], [role=textbox], [contenteditable=true], ' +
    'button, [role=button], a[href], [tabindex]:not([tabindex="-1"])'
  );

  // Yes/No button pairs (Ashby and others) behave like a radio group.
  const yesNo = new Map(); // parent element -> {yes, no}
  for (const el of nodes) {
    const t = el.tagName.toLowerCase();
    if (!(t === "button" || (el.getAttribute("role") || "") === "button")) continue;
    const tx = txt(el.textContent).toLowerCase();
    if (tx !== "yes" && tx !== "no") continue;
    const par = el.parentElement;
    if (!par) continue;
    const g = yesNo.get(par) || {};
    g[tx] = el;
    yesNo.set(par, g);
  }
  const yesNoDone = new Set();
  const isPressed = (b) => b.getAttribute("aria-pressed") === "true" || b.getAttribute("aria-checked") === "true" ||
    /(^|[\s_-])(selected|active|checked)([\s_-]|$)/i.test(b.className && b.className.baseVal === undefined ? b.className : "");

  for (const el of nodes) {
    const tagName = el.tagName.toLowerCase();
    const role = (el.getAttribute("role") || "").toLowerCase();
    // A fieldset's legend is its question, not a section heading, so it isn't counted here.
    const isHeading = /^h[1-6]$/.test(tagName) || role === "heading";
    if (isHeading) {
      if (shown(el)) { const t = ownText(el); if (t) section = t.slice(0, 120); }
      continue;
    }

    if ((tagName === "button" || role === "button") && /^(yes|no)$/i.test(txt(el.textContent)) && el.parentElement) {
      const g = yesNo.get(el.parentElement);
      if (g && g.yes && g.no) {
        if (yesNoDone.has(el.parentElement)) continue;
        yesNoDone.add(el.parentElement);
        if (!shown(g.yes) || g.yes.disabled) continue;
        const members = [g.yes, g.no];
        const f = base(g.yes, "radio", section);
        f.groupLabel = groupQuestion(g.yes, members);
        f.label = f.groupLabel || f.label;
        f.required = /\*\s*$/.test(f.label || "") || !!g.yes.closest("[aria-required=true]");
        f.options = members.map((m) => ({ id: tag(m), text: txt(m.textContent), value: txt(m.textContent), checked: isPressed(m) }));
        f.value = (f.options.find((o) => o.checked) || {}).value || "";
        f.custom = true;
        fields.push(f);
        continue;
      }
    }

    if (role === "radio" && tagName !== "input") {
      if (!shown(el)) continue;
      const grp = el.closest("[role=radiogroup]") || el.parentElement;
      const key = "rr:" + tag(grp);
      if (radiosDone.has(key)) continue;
      radiosDone.add(key);
      const members = [...grp.querySelectorAll("[role=radio]")];
      const f = base(el, "radio", section);
      f.groupLabel = groupQuestion(el, members);
      f.label = f.groupLabel || f.label;
      f.required = grp.getAttribute("aria-required") === "true" || /\*\s*$/.test(f.label || "");
      f.options = members.map((m) => ({ id: tag(m), text: txt(m.textContent) || m.getAttribute("aria-label") || "", value: txt(m.textContent), checked: m.getAttribute("aria-checked") === "true" }));
      f.value = (f.options.find((o) => o.checked) || {}).value || "";
      f.custom = true;
      fields.push(f);
      continue;
    }

    if ((role === "checkbox" || role === "switch") && tagName !== "input") {
      if (!shown(el)) continue;
      const f = base(el, "checkbox", section);
      f.value = el.getAttribute("aria-checked") === "true" ? "checked" : "";
      f.custom = true;
      fields.push(f);
      continue;
    }

    if ((role === "textbox" || el.getAttribute("contenteditable") === "true") && tagName !== "input" && tagName !== "textarea") {
      if (!shown(el) || el.getAttribute("aria-readonly") === "true") continue;
      if (el.closest("[role=combobox]")) continue;
      const multi = el.getAttribute("aria-multiline") === "true" || tagName === "div";
      const f = base(el, multi ? "textarea" : "text", section);
      f.value = txt(el.textContent);
      f.custom = true;
      fields.push(f);
      continue;
    }

    // "Select one" menus built from a plain button or div.
    if (!["input", "select", "textarea"].includes(tagName) && !["combobox", "listbox", "option"].includes(role) &&
        (el.getAttribute("aria-haspopup") || "").toLowerCase() !== "listbox" &&
        SELECT_ONE.test(txt(el.textContent)) && !el.querySelector("input, select, [aria-haspopup=listbox], [role=combobox]")) {
      if (!shown(el) || el.disabled || el.getAttribute("aria-disabled") === "true") continue;
      const f = withLegend(base(el, "listbox", section), el);
      if (SELECT_ONE.test(f.label)) f.label = txt(el.getAttribute("aria-label")) || f.label;
      fields.push(f);
      continue;
    }

    if (tagName === "input") {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      if (type === "password") { if (shown(el)) password = true; continue; }
      if (type === "submit" || type === "button") {
        if (shown(el)) buttons.push({ id: tag(el), text: txt(el.value || el.getAttribute("aria-label")), section, kind: "input" });
        continue;
      }
      const prompt = promptBox(el);
      const comboLike = prompt || role === "combobox" || !!el.getAttribute("aria-autocomplete") ||
        (el.getAttribute("aria-haspopup") || "").toLowerCase() === "listbox";
      if (SKIP_TYPES.has(type) && !comboLike) continue;
      if (el.disabled || (el.readOnly && !comboLike)) continue;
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
      const f = base(el, comboLike ? "combobox" : "text", section);
      if (comboLike) withLegend(f, el);
      f.prompt = prompt;
      f.value = prompt ? pillsOf(el) : comboLike ? shownValue(el, f.label) : (el.value || "");
      fields.push(f);
      continue;
    }

    if (tagName === "select") {
      if (el.disabled || !shown(el)) continue;
      const f = withLegend(base(el, "select", section), el);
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
      const f = withLegend(base(el, "combobox", section), el);
      f.value = shownValue(el, f.label) || (PLACEHOLDER_TEXT.test(ownText(el)) ? "" : ownText(el));
      fields.push(f);
      continue;
    }

    if ((el.getAttribute("aria-haspopup") || "").toLowerCase() === "listbox" && tagName !== "input" && role !== "combobox") {
      if (!shown(el) || el.disabled || el.getAttribute("aria-disabled") === "true") continue;
      const f = base(el, "listbox", section);
      const current = txt(el.textContent);
      f.value = PLACEHOLDER_TEXT.test(current) ? "" : current;
      if (!f.label || f.label === current) f.label = txt(el.getAttribute("aria-label")) || f.label;
      fields.push(withLegend(f, el));
      continue;
    }

    if (tagName === "button" || role === "button" || tagName === "a") {
      if (!shown(el) || el.disabled || el.getAttribute("aria-disabled") === "true") continue;
      if ((el.getAttribute("aria-haspopup") || "").toLowerCase() === "listbox") {
        const f = base(el, "listbox", section);
        const current = txt(el.textContent);
        f.value = PLACEHOLDER_TEXT.test(current) ? "" : current;
        if (!f.label || f.label === current) f.label = txt(el.getAttribute("aria-label")) || f.label;
        fields.push(withLegend(f, el));
        continue;
      }
      const t = txt(el.textContent || el.getAttribute("aria-label"));
      if (t && t.length <= 60) buttons.push({ id: tag(el), text: t, section, kind: tagName, type: (el.getAttribute("type") || "").toLowerCase() });
    }
  }

  const body = txt(document.body ? document.body.innerText || document.body.textContent : "").toLowerCase();
  const closed = /the page you are looking for doesn.?t exist|no longer accepting applications|(job|position|posting|opening|role) (you are looking for )?(is )?(no longer|not) (available|open|active|accepting)|(job|position|posting) has (expired|been (filled|closed|removed))|position has been filled/.test(body);
  const blocked = /request blocked|you have been blocked|access denied/.test(body) ||
    (/security check/.test(body) && /support id/.test(body));

  // Most application forms load an invisible reCAPTCHA. Only a check you can see counts, and one sitting
  // on a form full of fields doesn't stop the filling: you tick it yourself before you submit.
  const widget = [...document.querySelectorAll(
    'iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], iframe[src*="challenges.cloudflare"], ' +
    'iframe[title*="captcha" i], .g-recaptcha, .h-captcha, .cf-turnstile, #px-captcha'
  )].some((el) => {
    if (el.closest(".grecaptcha-badge") || /size=invisible/.test(el.getAttribute("src") || "")) return false;
    if (el.getAttribute("data-size") === "invisible") return false;
    if (assumeVisible) return true;
    const r = el.getBoundingClientRect();
    return shown(el) && r.width >= 150 && r.height >= 60;
  });
  const captcha = (widget && fields.length < 3) ||
    /verify (that )?you are (a )?human|i'?m not a robot|press (&|and) hold|verif(y|ies|ying) (that )?you are not a bot/.test(body);

  const heads = deepAll("h1, h2, [role=heading]").filter(shown).slice(0, 3).map((h) => ownText(h).toLowerCase()).join(" | ");
  const textInputs = fields.filter((f) => f.kind === "text" || f.kind === "combobox").length;
  const hasFile = fields.some((f) => f.kind === "file");
  // A sign-in / create-account page with no password box yet (email-code sign-in, "continue with email").
  const signin = !password && !hasFile && textInputs <= 3 &&
    (/(^|\W)(sign in|sign-in|log in|login|sign up|create (an |your )?account|register)(\W|$)/.test(heads) ||
      // Indeed heads its page "Ready to take the next step?": the words are underneath, or in the address.
      /create an account or sign in|sign in or create an account/.test(body) ||
      /(^|[./])(auth|login|signin)([./]|$)/.test((location.hostname + location.pathname).toLowerCase()));

  const heading = document.querySelector("h1, h2");
  return {
    url: location.href,
    title: document.title,
    heading: heading ? ownText(heading).slice(0, 120) : "",
    fields, buttons,
    flags: { captcha, password, signin, closed, blocked },
  };
}
