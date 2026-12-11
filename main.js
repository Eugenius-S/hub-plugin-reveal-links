// File paths in chats become links: a click opens the file itself in a new tab (not the hub's "Files"), a folder opens
// in Explorer (Finder on Mac); Cmd-click (Ctrl-click on Windows) shows the file selected in its folder. Any absolute path
// in a reply counts, with or without backticks: D:/..., D:\..., /Users/..., ~/..., with spaces, "!" and Cyrillic. Where
// a path ends is decided by the plugin's process (reveal.py) by the disk itself: what does not exist stays text.
// Only on the hub computer: the files and the windows are its own. A .md file opens in its app when the hub allows it
// (its /api/launch); otherwise in a tab, as any file.
const LOCAL = ["localhost", "127.0.0.1", "[::1]", "::1"].includes(location.hostname);
const MAC = /Mac/i.test(navigator.platform || navigator.userAgent);
// The process writes its port and this start's key next to this file (reveal.py DOOR); the hub serves it to its own page
// only, and the process answers only requests with the key
const DOOR = new URL("process.json", import.meta.url);
const KEY_HEADER = "X-Reveal-Token";
const HOST = location.hostname === "localhost" ? "localhost" : "127.0.0.1";   // the process listens on 127.0.0.1 only

// UI strings: English by default, Russian when the hub language is Russian (other languages fall back to English).
const STR = {
  en: { open: "Open in Files ({key}-click: show in {app})", file: "Open the file ({key}-click: show in {app})",
        dir: "Open the folder ({key}-click: show in {app})", finder: "Finder", explorer: "Explorer" },
  ru: { open: "Открыть в «Файлах» ({key}-клик показывает в {app})", file: "Открыть файл ({key}-клик показывает в {app})",
        dir: "Открыть папку ({key}-клик показывает в {app})", finder: "Finder", explorer: "Проводнике" },
};
// hub.lang is read at use time, not at module load
const say = (hub, k, v = {}) => {
  const s = (STR[hub.lang] ?? STR.en)[k] ?? STR.en[k];
  return s.replace(/\{(\w+)\}/g, (m, n) => v[n] ?? m);
};

// ---- the process ----------------------------------------------------------------------------------------------------
let base = null, key = "", looking = null, lastLook = 0;
const LOOK_AGAIN_MS = 30000;
function findProcess() {
  if (base) return Promise.resolve(base);
  if (looking) return looking;
  if (Date.now() - lastLook < LOOK_AGAIN_MS) return Promise.resolve(null);
  lastLook = Date.now();
  looking = (async () => {
    try {
      const r = await fetch(DOOR, { cache: "no-store", signal: AbortSignal.timeout(1500) });
      const d = r.ok ? await r.json() : null;
      if (!Number.isInteger(d?.port) || typeof d?.token !== "string" || !d.token) return null;
      key = d.token;
      return (base = `http://${HOST}:${d.port}`);
    } catch {
      return null;   // no process (not installed with it, not started yet)
    }
  })().finally(() => { looking = null; });
  return looking;
}
const keyed = (extra = {}) => ({ ...extra, [KEY_HEADER]: key });
async function call(route, body, ms = 8000) {
  if (!base) return null;
  try {
    const r = await fetch(base + route, { method: "POST", headers: keyed({ "Content-Type": "application/json" }),
      body: JSON.stringify(body), signal: AbortSignal.timeout(ms) });
    if (r.status === 403) { base = null; lastLook = 0; }   // a new start has a new key: read it again next time
    return r.ok ? await r.json() : null;
  } catch {
    base = null;   // the process went away (a restart): look for it again next time
    return null;
  }
}
// the file itself, from the process: a tab cannot send the key, so the process gives a one-time address for this file
// (/g/<id>/<path>: a relative address inside an HTML file finds its neighbours under the same id). Only a file inside the
// hub's "Files" roots gets one; null otherwise (the click then opens "Files", as without the process)
const GRANT_MS = 1500;
async function fileUrl(path, snap) {
  const at = base;
  const r = await call("/grant", { path, files_port: Number(snap?.files_port || 8788) }, GRANT_MS);
  return at && typeof r?.url === "string" && r.url.startsWith("/g/") ? at + r.url : null;
}

// ---- a .md file in its app ------------------------------------------------------------------------------------------
// The hub can open a .md file in this computer's app for it (its setting files.open_md_in_app, POST /api/launch on the
// page's own server, as the page itself asks it: X-Hub, same origin). The hub checks everything (the setting, this
// computer, a file in the owner's folders); on any refusal the link works as before. One budget for both requests, short:
// a window.open after it still counts as the click's own.
const MD = /\.md$/i;
const LAUNCH_MS = 3500;
async function hubPost(route, body, signal) {
  try {
    const r = await fetch(route, { method: "POST", headers: { "Content-Type": "application/json", "X-Hub": "1" },
      body: JSON.stringify(body), signal });
    return r.ok ? await r.json() : null;
  } catch {
    return null;
  }
}
// -> true when the hub opened the file. Where "Files" finds it: a feed link already says (#/<root>/<path>), any other
// path the hub resolves the way it resolves paths in replies (/api/paths)
async function launchMd(t) {
  const signal = AbortSignal.timeout(LAUNCH_MS);
  let { root, rel } = t.ask;
  if (!root) {
    const item = { path: t.ask.path, ...(t.ask.cwd ? { cwd: t.ask.cwd } : {}) };
    const m = (await hubPost("/api/paths", { items: [item] }, signal))?.items?.[0]?.open?.match(/^#\/([^/?]+)\/([^?]+)/);
    if (!m) return false;
    try { root = decodeURIComponent(m[1]); rel = decodeURIComponent(m[2]); } catch { return false; }
  }
  return (await hubPost("/api/launch", { root, path: rel }, signal))?.ok === true;
}
let launching = null;   // a launch in flight: another click meanwhile asks nothing

// "Files" roots (name -> folder) for the feed's links #/<root>/<path>; asked through the process, kept a minute
let roots = null, rootsAt = 0;
async function loadRoots(snap) {
  if (!base || Date.now() - rootsAt < 60000) return roots;
  rootsAt = Date.now();
  try {
    const r = await fetch(`${base}/roots?files_port=${encodeURIComponent(snap?.files_port || 8788)}`,
      { headers: keyed(), signal: AbortSignal.timeout(5000) });
    if (r.ok) roots = (await r.json()).roots || roots;
  } catch { /* stays as it was */ }
  return roots;
}
const join = (folder, rel) => {
  const sep = /^[A-Za-z]:\\/.test(folder) ? "\\" : "/";
  return folder.replace(/[\\/]+$/, "") + sep + rel.split("/").filter(Boolean).join(sep);
};

// ---- what a link points to --------------------------------------------------------------------------------------------
// link -> { path (absolute, when known), ask (what to send for a reveal), files (the "Files" address, or ""), kind } or
// null: our own link, a feed link (a "Files" address #/<root>/<path>?session=...), /open?path=... or file:///...
function target(a, snap) {
  const port = String(snap?.files_port || 8788), filesAt = `${location.protocol}//${location.hostname}:${port}`;
  if (a.dataset.rlPath) {   // our own link; with the process gone, "Files" opens it
    const path = a.dataset.rlPath;
    return { path, ask: { path }, files: `${filesAt}/open?path=${encodeURIComponent(path)}`, kind: a.dataset.rlKind };
  }
  let u;
  try { u = new URL(a.href, location.href); } catch { return null; }
  if (u.protocol === "file:") {
    const path = decodeURIComponent(u.pathname).replace(/^\/([A-Za-z]:)/, "$1");
    return { path, ask: { path }, files: `${filesAt}/open?path=${encodeURIComponent(path)}`, kind: kindOf(path) };
  }
  if (u.port !== port) return null;
  const sessionCwd = (name) => (name && (snap?.sessions || []).find((s) => s.name === name)?.cwd) || "";
  if (u.pathname === "/" && u.hash.startsWith("#/") && a.dataset.path) {
    const [where, query] = u.hash.slice(2).split("?");
    const parts = where.split("/"), root = decodeURIComponent(parts[0]), rel = parts.slice(1).map(decodeURIComponent).join("/");
    const q = new URLSearchParams(query || "");
    const path = roots?.[root] ? join(roots[root], rel) : "";
    return { path, ask: { path: a.dataset.path, cwd: sessionCwd(q.get("session")), root, rel, files_port: Number(port) },
             files: a.href, kind: kindOf(path) };
  }
  if (u.pathname !== "/open" || !u.searchParams.get("path")) return null;
  const p = u.searchParams.get("path"), cwd = u.searchParams.get("cwd") || sessionCwd(u.searchParams.get("session"));
  const path = /^([A-Za-z]:[\\/]|\/)/.test(p) ? p : "";
  return { path, ask: { path: p, cwd }, files: a.href, kind: kindOf(path) };
}

// ---- paths in the text ------------------------------------------------------------------------------------------------
// the start of an absolute path after a space, a quote or a bracket; the candidate runs to the end of the line, a backtick
// or a quote — the process cuts it where the existing path ends
const START = /(^|[\s"'«(\[`>=])((?:[A-Za-z]:[\\/]|~[\\/]|\/(?![\/\s]))[^\n`"'«»<>|*\t]*)/g;
const ABS = /^(?:[A-Za-z]:[\\/]|~[\\/]|\/(?![\/\s]))/;
const known = new Map();       // candidate text or absolute path -> {len, path, kind} | null, and when
const pending = new Set();     // candidates the process has not answered yet
const MISS_MS = 60000;
const kindOf = (path) => (path ? known.get(path)?.hit?.kind : undefined);
const cached = (text) => {
  const got = known.get(text);
  if (!got) return undefined;
  return got.hit || Date.now() - got.at < MISS_MS ? got.hit : undefined;
};

function candidates(text) {
  const out = [];
  for (const m of text.matchAll(START)) out.push({ at: m.index + m[1].length, text: m[2].replace(/\s+$/, "") });
  return out;
}

function makeLink(hub, hit, text) {
  const a = document.createElement("a");
  // the address a middle click or "open in a new tab" takes: "Files" (a plain click asks the process, see the click)
  const port = String(hub.snapshot?.()?.files_port || 8788);
  a.href = `${location.protocol}//${location.hostname}:${port}/open?path=${encodeURIComponent(hit.path)}`;
  a.target = "_blank";
  a.rel = "noopener";
  a.className = "rl-link";
  a.dataset.rlPath = hit.path;
  a.dataset.rlKind = hit.kind;
  a.title = say(hub, hit.kind === "dir" ? "dir" : "file", { key: MAC ? "⌘" : "Ctrl", app: say(hub, MAC ? "finder" : "explorer") });
  if (text != null) a.textContent = text;
  return a;
}

// the text nodes of a reply that may hold a path: not inside links, code blocks, our links, or a path the core is still
// checking (span.path-wait turns into a link or back into text by itself)
function texts(md) {
  const out = [], skip = new Set(["a", "pre", "code", "script", "style", "textarea"]);
  const walk = (n) => {
    for (let c = n.firstChild; c; c = c.nextSibling) {
      if (c.nodeType === 3) { if (c.nodeValue.length > 2) out.push(c); }
      else if (c.nodeType === 1 && !skip.has(c.localName) && !c.classList.contains("path-wait")) walk(c);
    }
  };
  walk(md);
  return out;
}

// inline code the core did not turn into a link (a Windows path, a name with "!" or Cyrillic): the whole code is the path
function codes(md) {
  return [...md.querySelectorAll("code")].filter((c) => !c.closest("pre, a, .path-wait") && ABS.test(c.textContent.trim()));
}

// one pass over a reply: what the process already knows becomes links, the rest is asked and the reply is passed again
function scanMd(hub, md, ask) {
  md.normalize();   // a path the core gave back as text is split into pieces: one piece of text is one candidate
  for (const code of codes(md)) {
    const text = code.textContent.trim(), line = text.match(/:\d+(?::\d+)?$/), path = line ? text.slice(0, -line[0].length) : text;
    const hit = cached(path);
    if (hit === undefined) { ask.add(path); continue; }
    if (!hit || hit.len !== path.length) continue;
    const a = makeLink(hub, hit, null);
    code.replaceWith(a);
    a.append(code);
  }
  for (const node of texts(md)) {
    const s = node.nodeValue, parts = [];
    let last = 0;
    for (const c of candidates(s)) {
      if (c.at < last || !c.text) continue;
      const hit = cached(c.text);
      if (hit === undefined) { ask.add(c.text); continue; }
      if (!hit) continue;
      parts.push(document.createTextNode(s.slice(last, c.at)), makeLink(hub, hit, s.slice(c.at, c.at + hit.len)));
      last = c.at + hit.len;
    }
    if (parts.length) node.replaceWith(...parts, document.createTextNode(s.slice(last)));
  }
}

// core feed links: what they point to on the disk (file or folder), so a click knows without waiting
function scanCoreLinks(hub, md, ask) {
  const snap = hub.snapshot();
  for (const a of md.querySelectorAll("a[href]")) {
    if (a.dataset.rlPath) continue;
    const t = target(a, snap);
    if (t?.path && cached(t.path) === undefined) ask.add(t.path);
  }
}

// ---- the plugin --------------------------------------------------------------------------------------------------------
export default function register(hub) {
  if (!LOCAL) return;
  const queue = new Set();
  let timer = null, mutating = false, observer = null;

  const run = async () => {
    timer = null;
    // a reply where the core still checks a path waits for it: its answer changes the text (a link or text again)
    const mds = [...queue].filter((m) => m.isConnected && !m.querySelector(".path-wait"));
    queue.clear();
    if (!mds.length) return;
    if (!(await findProcess())) {
      for (const m of mds) queue.add(m);   // no process (yet): the replies wait for it
      timer = setTimeout(run, LOOK_AGAIN_MS);
      return;
    }
    await loadRoots(hub.snapshot());
    const ask = new Set();
    mutating = true;
    try {
      for (const md of mds) { scanMd(hub, md, ask); scanCoreLinks(hub, md, ask); }
    } finally {
      observer?.takeRecords();   // our own links are not news
      mutating = false;
    }
    const batch = [...ask].filter((x) => !pending.has(x)).slice(0, 300);
    if (!batch.length) return;
    for (const x of batch) pending.add(x);
    const got = await call("/check", { items: batch });
    for (const x of batch) pending.delete(x);
    if (!got || !Array.isArray(got.items)) return;
    const now = Date.now();
    batch.forEach((x, i) => {
      const hit = got.items[i] || null;
      known.set(x, { hit, at: now });
      if (hit && hit.len === x.length) known.set(hit.path, { hit, at: now });
    });
    for (const md of mds) queue.add(md);
    schedule();
  };
  const schedule = () => { timer ||= setTimeout(run, 30); };
  const add = (n) => {
    if (n.nodeType === 3) n = n.parentElement;
    if (!n || n.nodeType !== 1) return;
    const md = n.closest(".md");
    if (md) queue.add(md);
    else for (const m of n.querySelectorAll?.(".md") || []) queue.add(m);
  };

  observer = new MutationObserver((records) => {
    if (mutating) return;
    for (const r of records) {
      add(r.target);
      for (const n of r.addedNodes) add(n);
    }
    if (queue.size) schedule();
  });
  observer.observe(document.body, { childList: true, subtree: true });
  for (const m of document.querySelectorAll(".md")) queue.add(m);
  schedule();

  document.addEventListener("mouseover", (e) => {
    const a = e.target.closest?.("a[href]");
    if (!a || a.dataset.reveal || a.dataset.rlPath) return;
    const t = target(a, hub.snapshot());
    if (!t) return;
    a.dataset.reveal = "1";
    const what = !base ? "open" : t.kind === "dir" ? "dir" : "file";
    a.title = say(hub, what, { key: MAC ? "⌘" : "Ctrl", app: say(hub, MAC ? "finder" : "explorer") });
  }, true);

  document.addEventListener("click", (e) => {
    if (e.button !== 0 || e.shiftKey || e.altKey) return;
    const a = e.target.closest?.("a[href]");
    const t = a && target(a, hub.snapshot());
    if (!t) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.detail > 1) return;   // the second click of a double click: the first one already opened it
    const reveal = MAC ? e.metaKey : e.ctrlKey;
    const files = () => { if (t.files) window.open(t.files, "_blank", "noopener"); };
    if (reveal || t.kind === "dir") {   // no process: "Files", as before
      call(reveal ? "/reveal" : "/open", t.ask).then((r) => { if (!r) files(); });
      return;
    }
    // a plain click on a file: the file itself in a new tab by a one-time address, or "Files" (no process, not in
    // "Files" roots). The address is asked after the click: the tab still opens within the click's own few seconds
    const before = async () => {
      const tab = (base && t.path && cached(t.path) !== null && await fileUrl(t.path, hub.snapshot())) || t.files;
      if (tab) window.open(tab, "_blank", "noopener");
    };
    if (launching) return;   // the first click is still asking
    const md = MD.test(t.path || t.ask.rel || t.ask.path || "");
    launching = (md ? launchMd(t) : Promise.resolve(false)).then((ok) => (ok ? null : before()))
      .finally(() => { launching = null; });
  }, true);
}
