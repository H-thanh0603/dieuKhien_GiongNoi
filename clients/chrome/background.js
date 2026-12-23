// Answers the local freefall-live tool, through its native messaging host, with
// the links and buttons of the tab in front, and clicks one of them. It does
// nothing on its own and talks to nothing but that host.
// Collecting elements by selector and naming them follows the approach of
// jev-voice (MIT, https://github.com/dgr8akki/jev-voice).

const HOST = "com.freefall.page";
const LIMIT = 150;
let port = null;

function connect() {
  if (port) return;
  port = chrome.runtime.connectNative(HOST);
  port.onMessage.addListener(answer);
  port.onDisconnect.addListener(() => {
    void chrome.runtime.lastError; // no host installed: try again later
    port = null;
  });
}

async function answer(request) {
  let reply;
  try {
    reply = await handle(request);
  } catch (error) {
    reply = { ok: false, error: String(error.message || error).slice(0, 200) };
  }
  port?.postMessage({ ...reply, id: request.id });
}

async function front() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!tab) throw new Error("không có tab nào đang mở");
  return { tab, focused: (await chrome.windows.get(tab.windowId)).focused };
}

async function run(tabId, func, args) {
  const [{ result }] = await chrome.scripting.executeScript({ target: { tabId }, func, args });
  return result;
}

async function handle(request) {
  const { tab, focused } = await front();
  if (request.op === "look") {
    const found = await run(tab.id, collect, [LIMIT]);
    return { ok: true, focused, tabId: tab.id, title: tab.title, ...found };
  }
  if (request.op === "click") {
    if (tab.id !== request.tabId) return { ok: false, error: "tab đã đổi" };
    const done = await run(tab.id, press, [request.snapshot, request.n]);
    if (done.open) await chrome.tabs.create({ url: done.open, windowId: tab.windowId });
    return done.error ? { ok: false, error: done.error } : { ok: true };
  }
  return { ok: false, error: "unknown request" };
}

// ---- the two functions below run inside the page, each on its own ----------

function collect(limit) {
  const WANTED =
    "a[href], button, input:not([type=hidden]):not([type=password]), textarea, select, summary, [onclick], " +
    "[role=button], [role=link], [role=tab], [role=menuitem], [role=option], [role=checkbox], [role=switch], " +
    "[role=radio], [role=combobox], [role=treeitem], [contenteditable=''], [contenteditable=true]";
  const TYPED = "[contenteditable=''], [contenteditable=true]";
  const clean = (text) => (text || "").replace(/\s+/g, " ").trim().slice(0, 80);
  // The first two lines only: a chat or mail row goes on with the message itself.
  const head = (text) => clean((text || "").split("\n").map((l) => l.trim()).filter(Boolean).slice(0, 2).join(" · "));
  // A name, never what was typed into a field.
  const labelOf = (el) => {
    const root = el.getRootNode();
    const by = (el.getAttribute("aria-labelledby") || "")
      .split(/\s+/)
      .map((id) => (id && root.getElementById?.(id)?.textContent) || "")
      .join(" ");
    const given = clean(by) || clean(el.getAttribute("aria-label"));
    if (given) return given;
    if (el.matches(`input, textarea, select, ${TYPED}`)) {
      if (["button", "submit", "reset"].includes(el.type)) return clean(el.value || el.title);
      return clean(
        el.labels?.[0]?.innerText || el.getAttribute("placeholder") || el.getAttribute("data-placeholder") ||
          el.title || el.getAttribute("name"),
      );
    }
    return (
      head(el.innerText) || clean(el.title) || clean(el.querySelector("img[alt]")?.alt) ||
      clean(el.querySelector("svg title")?.textContent)
    );
  };
  const seen = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.bottom <= 0 || r.right <= 0 || r.top >= innerHeight || r.left >= innerWidth)
      return false;
    if (el.closest("[inert]") || !el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
    const x = Math.min(Math.max(r.left + r.width / 2, 0), innerWidth - 1);
    const y = Math.min(Math.max(r.top + r.height / 2, 0), innerHeight - 1);
    let hit = document.elementFromPoint(x, y);
    while (hit?.shadowRoot) {
      const inner = hit.shadowRoot.elementFromPoint(x, y);
      if (!inner || inner === hit) break;
      hit = inner;
    }
    return !hit || el.contains(hit) || hit.contains(el); // else something lies over it
  };

  const named = [];
  const pointed = []; // no role, but the cursor says it can be clicked
  const walk = (root) => {
    for (const el of root.querySelectorAll("*")) {
      if (el.shadowRoot) walk(el.shadowRoot);
      if (el.parentElement?.closest(TYPED)) continue;
      if (el.matches(WANTED)) {
        if (seen(el)) named.push(el);
      } else if (
        getComputedStyle(el).cursor === "pointer" &&
        (!el.parentElement || getComputedStyle(el.parentElement).cursor !== "pointer") &&
        !el.closest(WANTED) && !el.querySelector(WANTED) && seen(el)
      ) {
        pointed.push(el);
      }
    }
  };
  walk(document);

  const els = [];
  const labels = [];
  const elements = [];
  const known = new Set();
  for (const el of [...named, ...pointed]) {
    if (elements.length >= limit) break;
    const label = labelOf(el);
    const link = el.closest("a[href]");
    const key = `${label}\n${link?.href || ""}`;
    if (!label || (link && known.has(key))) continue;
    known.add(key);
    const field = el.matches(`input:not([type=button]):not([type=submit]):not([type=reset]), textarea, ${TYPED}`);
    elements.push({ n: els.length, kind: field ? "field" : link ? "link" : "button", label });
    els.push(el);
    labels.push(label);
  }
  const snapshot = Math.random().toString(36).slice(2);
  window.__freefall = { snapshot, els, labels, labelOf };
  return { snapshot, elements };
}

function press(snapshot, n) {
  const s = window.__freefall;
  const el = s && s.snapshot === snapshot ? s.els[n] : null;
  if (!el || !el.isConnected || s.labelOf(el) !== s.labels[n]) return { error: "trang đã đổi" };
  const link = el.closest("a[href]");
  // A script's click may not open a tab: the worker does.
  if (link?.target === "_blank" && /^https?:/.test(link.href)) return { open: link.href };
  const r = el.getBoundingClientRect();
  const at = {
    bubbles: true, cancelable: true, composed: true, view: window, button: 0,
    clientX: r.left + r.width / 2, clientY: r.top + r.height / 2,
  };
  el.dispatchEvent(new PointerEvent("pointerdown", { ...at, pointerId: 1, isPrimary: true }));
  el.dispatchEvent(new MouseEvent("mousedown", at));
  el.focus?.();
  el.dispatchEvent(new PointerEvent("pointerup", { ...at, pointerId: 1, isPrimary: true }));
  el.dispatchEvent(new MouseEvent("mouseup", at));
  if (el.click) el.click();
  else el.dispatchEvent(new MouseEvent("click", at));
  return {};
}

chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
chrome.tabs.onActivated.addListener(connect);
chrome.alarms.create("reconnect", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(connect);
connect();
