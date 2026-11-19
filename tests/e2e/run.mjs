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
  for (let i = 0; i < 40 && !others().some((u) => u.includes("/f/")); i++) await sleep(100);
  const tabs = others();
  check(tabs.length === 1 && tabs[0].startsWith(`http://127.0.0.1:${S.proc}/f/`), "a click opens one new tab with the file", tabs.join(" "));
  if (tabs.length) check((await tabText(tabs[0])).includes("Сценарий v3"), "the tab shows the file as it is");
  check(!(await js("location.href")).includes("/f/"), "the hub page stays where it was");
  check(await js("__errors.length") === 0, "no errors on the page", await js("JSON.stringify(__errors)"));
  let rec = await record();
  check(rec.opened.length === 0 && rec.launched.length === 0, "a click opens neither Files nor Explorer", JSON.stringify(rec));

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
  for (let i = 0; i < 40 && !others().some((u) => u.includes("/f/")); i++) await sleep(100);
  const core = others();
  check(core.length === 1 && core[0].startsWith(`http://127.0.0.1:${S.proc}/f/`), "a click on a core file link opens the file", core.join(" "));
  if (core.length) check((await tabText(core[0])).includes("Сценарий v3"), "…the same file");
  await closeOthers();
  await click("#core a", { modifiers: MOD });
  for (let i = 0; i < 40 && (await record()).launched.length < 3; i++) await sleep(100);
  rec = await record();
  check(JSON.stringify(rec.launched[2]) === JSON.stringify(S.reveal), "Ctrl-click on a core link shows the file", JSON.stringify(rec.launched));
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
