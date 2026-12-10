// Reads a page and acts on it. Used by the Jarvis extension and by Jarvis's own browser.
// kept across injections, so ids still point at what was last read
window.__jarvis ||= (() => {
  const SELECTOR =
    'a[href], button, input, textarea, select, summary, [contenteditable=""], ' +
    '[contenteditable="true"], [role="button"], [role="link"], [role="textbox"], ' +
    '[role="combobox"], [role="menuitem"], [role="tab"], [role="option"], [role="checkbox"]';
  let seen = new Map(); // id -> the element and the label it had when it was read

  function* walk(root) {
    for (const node of root.querySelectorAll("*")) {
      if (node.matches(SELECTOR)) yield node;
      if (node.shadowRoot) yield* walk(node.shadowRoot);
    }
  }

  function visible(el) {
    const box = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return box.width > 1 && box.height > 1 && style.visibility !== "hidden" && !el.disabled;
  }

  const clean = (text) => (text || "").replace(/\s+/g, " ").trim().slice(0, 100);

  // both the hidden name and the visible words: a "Send" in either one must be seen
  function labelOf(el) {
    const button = el.tagName === "INPUT" && ["submit", "button", "reset"].includes(el.type);
    const shown = clean(button ? el.value : el.tagName === "SELECT" ? "" : el.innerText);
    const named = clean(
      el.getAttribute("aria-label") ||
        el.labels?.[0]?.innerText ||
        el.getAttribute("placeholder") ||
        el.getAttribute("title") ||
        el.querySelector?.("img[alt]")?.alt ||
        el.getAttribute("name"),
    );
    if (!named || shown.toLowerCase().includes(named.toLowerCase())) return shown;
    return shown ? `${named} (${shown})` : named;
  }

  function describe(el, id) {
    const type = (el.getAttribute("type") || "").toLowerCase();
    const label = labelOf(el);
    const hints = `${label} ${el.getAttribute("autocomplete") || ""} ${el.name || ""}`;
    const secret =
      type === "password" ||
      (/^(INPUT|TEXTAREA)$/.test(el.tagName) &&
        /password|one-time|otp|cvv|cvc|card number|cc-|\bpin\b/i.test(hints));
    const search =
      el.tagName === "INPUT" &&
      (type === "search" || /search/i.test(hints) || !!el.closest('[role="search"]'));
    return { id, kind: el.getAttribute("role") || el.tagName.toLowerCase(), label, type, search, secret };
  }

  function snapshot() {
    const found = [...walk(document)].filter(visible);
    const onScreen = (el) => {
      const box = el.getBoundingClientRect();
      return box.bottom > 0 && box.top < innerHeight;
    };
    const ordered = [...found.filter(onScreen), ...found.filter((el) => !onScreen(el))];
    seen = new Map();
    const elements = ordered.slice(0, 120).map((el, index) => {
      const item = describe(el, index + 1);
      seen.set(item.id, { el, label: item.label });
      return item;
    });
    const text = (document.body?.innerText || "").replace(/\n{2,}/g, "\n").slice(0, 6000);
    return { url: location.href, title: document.title, text, elements };
  }

  function find(id) {
    const found = seen.get(id);
    if (!found || !found.el.isConnected) throw new Error("that element is gone");
    // what was approved is what gets clicked: a page may rename a button meanwhile
    if (labelOf(found.el) !== found.label) throw new Error("that element has changed");
    return found.el;
  }

  function type(el, text, submit) {
    el.focus();
    if (el.tagName === "INPUT" || el.tagName === "TEXTAREA") {
      const proto = el.tagName === "INPUT" ? HTMLInputElement : HTMLTextAreaElement;
      Object.getOwnPropertyDescriptor(proto.prototype, "value").set.call(el, text);
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    } else {
      document.execCommand("selectAll", false);
      document.execCommand("insertText", false, text);
    }
    if (!submit) return;
    const enter = { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true };
    const unhandled = el.dispatchEvent(new KeyboardEvent("keydown", enter));
    el.dispatchEvent(new KeyboardEvent("keyup", enter));
    if (unhandled && el.form) el.form.requestSubmit();
  }

  function act(action) {
    if (action.action === "scroll") return window.scrollBy(0, innerHeight * 0.8);
    if (action.action === "back") return history.back();
    const el = find(action.id);
    el.scrollIntoView({ block: "center" });
    if (action.action === "click") el.click();
    else if (action.action === "type") type(el, action.text, action.submit);
  }

  return { snapshot, act, find };
})();
