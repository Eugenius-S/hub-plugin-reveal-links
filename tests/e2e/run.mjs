// e2e of reveal-links in a headless Chrome of its own (own profile, own DevTools port): the stub page (stub.py) with the
// plugin and its process, real files with spaces, "!" and Cyrillic in the path. The process records what it would open.
// Run: node tests/e2e/run.mjs [<folder for temporary files>]   CHROME=<chrome> to pick the browser
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const TMP = process.argv[2] || tmpdir();
const CHROME = process.env.CHROME || [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome",
].find(existsSync);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failed = 0, passed = 0;
const check = (ok, what, extra = "") => {
  if (ok) passed++; else failed++;
  console.log(`${ok ? "ok  " : "FAIL"} ${what}${ok || !extra ? "" : `: ${extra}`}`);
};

// ---- the stand -----------------------------------------------------------------------------------------------------
const stub = spawn(process.env.PYTHON || "python", ["-X", "utf8", join(HERE, "stub.py"), TMP], { stdio: ["pipe", "pipe", "inherit"] });
const S = JSON.parse(await new Promise((res, rej) => {
  createInterface({ input: stub.stdout }).once("line", res);
  stub.once("exit", (c) => rej(new Error(`stub exited ${c}`)));
}));
const profile = mkdtempSync(join(TMP, "rl-chrome-"));
const chrome = spawn(CHROME, ["--headless=new", `--user-data-dir=${profile}`, "--remote-debugging-port=0", "--no-first-run",
  "--no-default-browser-check", "--disable-extensions", "about:blank"], { stdio: "ignore" });

let ws, seq = 0;
const waiting = new Map(), targets = new Map();
async function connect() {
  const file = join(profile, "DevToolsActivePort");
  for (let i = 0; i < 100 && !existsSync(file); i++) await sleep(100);
  const [port, path] = readFileSync(file, "utf8").split("\n");
  ws = new WebSocket(`ws://127.0.0.1:${port}${path}`);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (m) => {
    const msg = JSON.parse(m.data);
    if (msg.id && waiting.has(msg.id)) {
      const { res, rej } = waiting.get(msg.id);
      waiting.delete(msg.id);
      msg.error ? rej(new Error(JSON.stringify(msg.error))) : res(msg.result);
    } else if (msg.method === "Target.targetCreated" || msg.method === "Target.targetInfoChanged") {
      const t = msg.params.targetInfo;
      if (t.type === "page") targets.set(t.targetId, t.url);
    } else if (msg.method === "Target.targetDestroyed") {
      targets.delete(msg.params.targetId);
    }
  };
}
const cdp = (method, params = {}, sessionId) => new Promise((res, rej) => {
  const id = ++seq;
  const timer = setTimeout(() => { waiting.delete(id); rej(new Error(`${method}: timeout`)); }, 15000);
  waiting.set(id, { res: (v) => { clearTimeout(timer); res(v); }, rej: (e) => { clearTimeout(timer); rej(e); } });
  ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
});

let page, pageId;
const js = async (expr, sid = page) => {
  const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }, sid);
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
  return r.result.value;
};
async function until(expr, ms = 8000, sid = page) {
  const end = Date.now() + ms;
  let v;
  while (Date.now() < end) { if ((v = await js(expr, sid))) return v; await sleep(100); }
  return v;
}
async function click(selector, { modifiers = 0, count = 1 } = {}) {
  const box = await js(`(() => { const el = document.querySelector(${JSON.stringify(selector)});
    el.scrollIntoView({ block: "center" }); const r = el.getBoundingClientRect();
    return { x: r.left + Math.min(r.width / 2, 20), y: r.top + r.height / 2 }; })()`);
  await cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: box.x, y: box.y }, page);
  for (let c = 1; c <= count; c++) {
    for (const type of ["mousePressed", "mouseReleased"])
      await cdp("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: c, modifiers }, page);
  }
}
const others = () => [...targets].filter(([id]) => id !== pageId).map(([, url]) => url);
async function closeOthers() {
  for (const id of [...targets.keys()]) if (id !== pageId) await cdp("Target.closeTarget", { targetId: id }).catch(() => {});
  await sleep(200);
}
const record = async () => (await fetch(`http://127.0.0.1:${S.page}/launched`)).json();
async function tabText(url) {
  const id = [...targets].find(([, u]) => u === url)?.[0];
  const { sessionId } = await cdp("Target.attachToTarget", { targetId: id, flatten: true });
  return until("document.readyState === 'complete' && document.body ? document.body.innerText : ''", 8000, sessionId);
}

// ---- the scenarios -------------------------------------------------------------------------------------------------
const fwd = (p) => p.replaceAll("\\", "/");
const WIN = /^[A-Za-z]:/.test(S.md);
try {
  await connect();
  await cdp("Target.setDiscoverTargets", { discover: true });
  ({ targetId: pageId } = await cdp("Target.createTarget", { url: "about:blank" }));
  ({ sessionId: page } = await cdp("Target.attachToTarget", { targetId: pageId, flatten: true }));
  await cdp("Page.enable", {}, page);
  await cdp("Page.bringToFront", {}, page);
  await cdp("Emulation.setFocusEmulationEnabled", { enabled: true }, page);
  await cdp("Page.navigate", { url: `http://127.0.0.1:${S.page}/?proc=${S.proc}` }, page);
  check(await until("globalThis.__rlReady === true"), "the plugin loads on the page");

  const rel = fwd(S.md).split("/").slice(-5).map(encodeURIComponent).join("/");   // Студия/…/scenario-v3.md under "proj"
  const add = (id, html) => js(`(() => { const d = document.createElement("div"); d.className = "md"; d.id = ${JSON.stringify(id)};
    d.innerHTML = ${JSON.stringify(html)}; document.getElementById("feed").append(d); })()`);
  const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;");
  await add("plain", `<p>Готово: ${esc(fwd(S.md))}, проверь его.</p>`);
  if (WIN) await add("back", `<p>Файл <code>${esc(S.md)}</code> и всё</p>`);
  await add("code", `<p>Код <code>${esc(fwd(S.md))}:12</code></p>`);
  await add("dir", `<p>Папка ${esc(fwd(S.deep))}</p>`);
  await add("missing", `<p>Нет: ${esc(fwd(S.deep))}/scenario-v9.md и ${esc(fwd(S.disk))}/нет такой/x.md</p>`);
  await add("wait", `<p>Ждёт: <span class="path-wait">${esc(fwd(S.note))}</span></p>`);
  await add("core", `<p><a href="http://127.0.0.1:${S.page}/#/proj/${rel}?session=s1" data-path="${esc(fwd(S.md))}">scenario-v3.md</a></p>`);
  await add("outside", `<p>Вне: ${esc(fwd(S.outside))}</p>`);
  await add("html", `<p>Страница: ${esc(fwd(S.html))}</p>`);

  // 1. a path with spaces, "!" and Cyrillic, no backticks: the link is exactly the path, the sentence goes on as text
  const plain = await until(`document.querySelector("#plain a.rl-link")?.textContent`);
  check(plain === fwd(S.md), "a path without backticks becomes a link of exactly the path", plain);
  check(await js(`document.querySelector("#plain p").textContent`) === `Готово: ${fwd(S.md)}, проверь его.`,
    "the text around the link is unchanged");
  if (WIN) check(await until(`!!document.querySelector("#back a.rl-link > code")`), "a Windows path in backticks becomes a link");
  check(await until(`document.querySelector("#code a.rl-link")?.dataset.rlKind === "file"`), "a path with :line in backticks becomes a link");
  check(await until(`document.querySelector("#dir a.rl-link")?.dataset.rlKind === "dir"`), "a folder becomes a link to the folder");
  // 2. a path that does not exist stays text (also not a link to its folder)
  await sleep(800);
  check(await js(`document.querySelectorAll("#missing a").length`) === 0, "a missing path does not become a link",
    await js(`document.querySelector("#missing").innerHTML`));
  // 3. the core still checks a path (span.path-wait): the plugin waits; the core gives it back as text — it becomes a link
  check(await js(`document.querySelectorAll("#wait a").length`) === 0, "a path the core is checking is left alone");
  await js(`(() => { const s = document.querySelector("#wait .path-wait"); s.replaceWith(document.createTextNode(s.textContent)); })()`);
  check(await until(`document.querySelector("#wait a.rl-link")?.textContent`) === fwd(S.note), "after the core, the path becomes a link");

  // 4. a click opens the file itself in a new tab, from the process, not "Files"
  await closeOthers();
  await click("#plain a.rl-link");
  await until("true", 100);
  for (let i = 0; i < 40 && !others().some((u) => u.includes("/g/")); i++) await sleep(100);
  const tabs = others();
  check(tabs.length === 1 && tabs[0].startsWith(`http://127.0.0.1:${S.proc}/g/`), "a click opens one new tab with the file", tabs.join(" "));
  if (tabs.length) check((await tabText(tabs[0])).includes("Сценарий v3"), "the tab shows the file as it is");
  check(!(await js("location.href")).includes("/g/"), "the hub page stays where it was");
  check(await js("__errors.length") === 0, "no errors on the page", await js("JSON.stringify(__errors)"));
  let rec = await record();
  check(rec.opened.length === 0 && rec.launched.length === 0, "a click opens neither Files nor Explorer", JSON.stringify(rec));
  const token = (await (await fetch(`http://127.0.0.1:${S.page}/process.json`)).json()).token;
  check(tabs.length === 1 && !tabs[0].includes(token), "the key is not in the tab's address");
  // any program of this computer: no file by its path, no file by a made-up id
  const direct = await fetch(`http://127.0.0.1:${S.proc}/f/${fwd(S.md).split("/").filter(Boolean).map(encodeURIComponent).join("/")}`);
  check(direct.status === 404, "the old /f/<path> gives no file", direct.status);
  const forged = await fetch(`http://127.0.0.1:${S.proc}/g/${"A".repeat(32)}/${fwd(S.md).split("/").filter(Boolean).map(encodeURIComponent).join("/")}`);
  check(forged.status === 404, "a made-up id gives no file", forged.status);

  // 4a. a file in no "Files" root: no tab of the process, "Files" decides
  await closeOthers();
  await click("#outside a.rl-link");
  for (let i = 0; i < 40 && !(await record()).opened.length; i++) await sleep(100);
  await sleep(300);
  rec = await record();
  check(rec.opened.length === 1 && others().length === 1 && !others()[0].includes("/g/"),
    "a file outside the roots opens in Files, not from the process", JSON.stringify(rec.opened) + " " + others().join(" "));
  // 4b. an HTML file shows a picture next to it (its own id)
  await closeOthers();
  await click("#html a.rl-link");
  for (let i = 0; i < 40 && !others().some((u) => u.includes("/g/")); i++) await sleep(100);
  const htab = others().find((u) => u.includes("/g/"));
  if (htab) {
    const id = [...targets].find(([, u]) => u === htab)[0];
    const { sessionId } = await cdp("Target.attachToTarget", { targetId: id, flatten: true });
    check(await until("document.getElementById('pic')?.complete && document.getElementById('pic').naturalWidth > 0", 8000, sessionId),
      "an HTML file loads the picture next to it");
  } else check(false, "an HTML file opens in a tab", others().join(" "));

  // 5. a double click opens it once
  await closeOthers();
  await click("#plain a.rl-link", { count: 2 });
  await sleep(1500);
  check(others().length === 1, "a double click opens one tab, not two", others().join(" "));

  // 6. Ctrl-click (Cmd on a Mac) shows the file in Explorer (Finder): the process is asked, no tab
  await closeOthers();
  const MOD = (await js("/Mac/i.test(navigator.platform)")) ? 4 : 2;
  await click("#plain a.rl-link", { modifiers: MOD });
  for (let i = 0; i < 40 && !(await record()).launched.length; i++) await sleep(100);
  rec = await record();
  check(JSON.stringify(rec.launched) === JSON.stringify([S.reveal]), "Ctrl-click shows the file in Explorer", JSON.stringify(rec.launched));
  await sleep(500);
  check(others().length === 0, "Ctrl-click opens no tab", others().join(" "));

  // 7. a folder opens in Explorer (Finder)
  await click("#dir a.rl-link");
  for (let i = 0; i < 40 && (await record()).launched.length < 2; i++) await sleep(100);
  rec = await record();
  check(JSON.stringify(rec.launched[1]) === JSON.stringify(S.open), "a click on a folder opens it in Explorer", JSON.stringify(rec.launched));

  // 8. the core's own file link: a click opens the file too, Ctrl-click shows it
  await closeOthers();
  await until(`document.querySelector("#core a")?.dataset.reveal || true`);
  await sleep(300);
  await click("#core a");
  for (let i = 0; i < 40 && !others().some((u) => u.includes("/g/")); i++) await sleep(100);
  const core = others();
  check(core.length === 1 && core[0].startsWith(`http://127.0.0.1:${S.proc}/g/`), "a click on a core file link opens the file", core.join(" "));
  if (core.length) check((await tabText(core[0])).includes("Сценарий v3"), "…the same file");
  await closeOthers();
  await click("#core a", { modifiers: MOD });
  for (let i = 0; i < 40 && (await record()).launched.length < 3; i++) await sleep(100);
  rec = await record();
  check(JSON.stringify(rec.launched[2]) === JSON.stringify(S.reveal), "Ctrl-click on a core link shows the file", JSON.stringify(rec.launched));

  // 9. a .md file in its app: the hub said ok, so no tab; the path goes through /api/paths, both with X-Hub
  const mode = (m) => fetch(`http://127.0.0.1:${S.page}/mode?launch=${m}`);
  const hubAsked = async () => (await record()).hub;
  const launches = async () => (await hubAsked()).filter((h) => h.route === "/api/launch");
  const relPath = decodeURIComponent(rel);
  await closeOthers();
  await mode("ok");
  await click("#plain a.rl-link");
  for (let i = 0; i < 40 && !(await launches()).length; i++) await sleep(100);
  await sleep(800);
  let asked = await hubAsked();
  check(JSON.stringify(asked.map((h) => h.route)) === JSON.stringify(["/api/paths", "/api/launch"]),
    "a click on a .md asks the hub where it is, then to open it", JSON.stringify(asked));
  check(JSON.stringify(asked.at(-1)?.body) === JSON.stringify({ root: "proj", path: relPath }), "…by its root and path",
    JSON.stringify(asked.at(-1)?.body));
  check(asked.every((h) => h.x_hub === "1"), "…as the page asks (X-Hub)");
  check(others().length === 0, "the hub opened it: no tab", others().join(" "));

  // 10. a core feed link already knows its root and path: straight to /api/launch
  await mode("ok");
  await click("#core a");
  for (let i = 0; i < 40 && !(await launches()).length; i++) await sleep(100);
  await sleep(800);
  asked = await hubAsked();
  check(asked.length === 1 && JSON.stringify(asked[0].body) === JSON.stringify({ root: "proj", path: relPath }),
    "a core link to a .md opens in its app by its own root and path", JSON.stringify(asked));
  check(others().length === 0, "…no tab", others().join(" "));

  // 11. the hub refuses (the setting off, an error): the click works as before, one tab with the file
  for (const m of ["off", "err"]) {
    await closeOthers();
    await mode(m);
    await click("#plain a.rl-link");
    for (let i = 0; i < 40 && !others().some((u) => u.includes("/g/")); i++) await sleep(100);
    const t = others();
    check(t.length === 1 && t[0].startsWith(`http://127.0.0.1:${S.proc}/g/`), `refused (${m}): the file opens in a tab as before`,
      t.join(" "));
    check((await launches()).length === 1, `refused (${m}): the hub was asked once`);
  }

  // 12. not a .md: as before, the hub is not asked
  await closeOthers();
  await mode("ok");
  await click("#wait a.rl-link");
  for (let i = 0; i < 40 && !others().some((u) => u.includes("/g/")); i++) await sleep(100);
  check(others().length === 1, "a click on a .txt opens it in a tab as before", others().join(" "));
  check((await hubAsked()).length === 0, "…and asks the hub nothing", JSON.stringify(await hubAsked()));

  // 13. Ctrl-click on a .md still shows it in Explorer (Finder), the hub is not asked
  await closeOthers();
  const shown = (await record()).launched.length;
  await click("#plain a.rl-link", { modifiers: MOD });
  for (let i = 0; i < 40 && (await record()).launched.length === shown; i++) await sleep(100);
  await sleep(500);
  check((await record()).launched.length === shown + 1 && (await hubAsked()).length === 0,
    "Ctrl-click on a .md shows it in Explorer, not in its app", JSON.stringify(await hubAsked()));

  // 14. a double click, and a second click while the hub still answers: one launch
  await mode("slow");
  await click("#plain a.rl-link", { count: 2 });
  await sleep(300);
  await click("#plain a.rl-link");
  await sleep(2500);
  check((await launches()).length === 1, "clicks while a launch is on its way ask the hub once", JSON.stringify(await launches()));
  check(others().length === 0, "…no tab", others().join(" "));
  check(await js("__errors.length") === 0, "no errors on the page", await js("JSON.stringify(__errors)"));
} catch (e) {
  failed++;
  console.log(`FAIL ${e.stack || e}`);
} finally {
  try { ws?.close(); } catch { /* gone */ }
  chrome.kill();
  stub.stdin.end();
  await sleep(1000);
  rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 300 });
}
console.log(`\n${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
