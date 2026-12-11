"""The e2e stand: a disk with real files, the plugin's process (reveal.py) that records what it would launch instead of
opening windows, and a stub of the hub page with its "Files" (/api/roots, /open). Prints one JSON line with the addresses,
then serves until stdin closes."""
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, PLUGIN)
import reveal  # noqa: E402

DEEP = ["!!Work", "!!! Design", "!Проекты", "Студия", "Ads", "Demo Video", "Script"]

disk = os.path.realpath(tempfile.mkdtemp(prefix="rl-e2e-", dir=sys.argv[1] if len(sys.argv) > 1 else None))
deep = os.path.join(disk, *DEEP)
os.makedirs(deep)
md = os.path.join(deep, "scenario-v3.md")
with open(md, "w", encoding="utf-8", newline="") as f:
    f.write("# Сценарий v3\nкадр 1\n")
notes = os.path.join(disk, "Заметки")   # the second "Files" root
os.makedirs(notes)
note = os.path.join(notes, "note.txt")
with open(note, "w", encoding="utf-8", newline="") as f:
    f.write("заметка\n")
outside = os.path.join(disk, "outside.txt")   # on the disk, but in no "Files" root: no tab, "Files" decides
with open(outside, "w", encoding="utf-8", newline="") as f:
    f.write("снаружи\n")
html = os.path.join(deep, "page.html")   # an HTML file loads a picture next to it under its own id
shutil.copy(os.path.join(PLUGIN, "icon.png"), os.path.join(deep, "pic.png"))
with open(html, "w", encoding="utf-8", newline="") as f:
    f.write('<!doctype html><meta charset="utf-8"><p>страница</p><img id="pic" src="pic.png">\n')
ROOTS = [{"name": "proj", "path": os.path.join(disk, *DEEP[:3])}, {"name": "notes", "path": notes}]

launched, opened, hub, mode = [], [], [], ["off"]
reveal.Handler.launch = staticmethod(launched.append)
door = tempfile.mkdtemp(prefix="rl-door-", dir=sys.argv[1] if len(sys.argv) > 1 else None)
proc = reveal.serve(range(48760, 48790), door=door)   # the page reads its key as the hub serves it: next to main.js


class Page(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        if u.path == "/":
            return self.send(200, open(os.path.join(HERE, "page.html"), encoding="utf-8").read(), "text/html; charset=utf-8")
        if u.path == "/main.js":
            return self.send(200, open(os.path.join(PLUGIN, "main.js"), "rb").read(), "text/javascript")
        if u.path == "/process.json":
            return self.send(200, open(os.path.join(door, reveal.DOOR), "rb").read(), "application/json")
        if u.path == "/api/roots":
            return self.send(200, json.dumps(ROOTS), "application/json")
        if u.path == "/open":   # "Files": the stand only records that it was asked
            opened.append(urllib.parse.parse_qs(u.query).get("path", [""])[0])
            return self.send(200, "files", "text/plain; charset=utf-8")
        if u.path == "/launched":
            return self.send(200, json.dumps({"launched": launched, "opened": opened, "hub": hub}), "application/json")
        if u.path == "/mode":   # how the stub hub answers /api/launch: ok, off (403, the setting), err (500), slow (ok later)
            mode[0] = urllib.parse.parse_qs(u.query).get("launch", ["off"])[0]
            hub.clear()
            return self.send(200, "{}", "application/json")
        return self.send(404, "no", "text/plain")

    def do_POST(self):
        """The hub page's own API the plugin asks for a .md click: /api/paths (where a path leads in "Files") and
        /api/launch (open it in its app). Every request is recorded with its X-Hub header."""
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        hub.append({"route": self.path, "body": body, "x_hub": self.headers.get("X-Hub")})
        if self.path == "/api/paths":
            proj = os.path.join(disk, *DEEP[:3])
            out = []
            for it in body.get("items") or []:
                p = os.path.normpath(it.get("path") or "")
                rel = os.path.relpath(p, proj) if os.path.isfile(p) and p.startswith(proj + os.sep) else ""
                out.append({"open": "#/proj/" + urllib.parse.quote(rel.replace(os.sep, "/"))} if rel else {})
            return self.send(200, json.dumps({"items": out}), "application/json")
        if self.path == "/api/launch":
            if mode[0] == "slow":
                time.sleep(1.5)
            if mode[0] in ("ok", "slow"):
                return self.send(200, json.dumps({"ok": True}), "application/json")
            if mode[0] == "err":
                return self.send(500, json.dumps({"error": "boom"}), "application/json")
            return self.send(403, json.dumps({"error": "off"}), "application/json")
        return self.send(404, "{}", "application/json")


page = reveal.Server(("127.0.0.1", 0), Page)
for s in (proc, page):
    threading.Thread(target=s.serve_forever, daemon=True).start()
print(json.dumps({"page": page.server_address[1], "proc": proc.server_address[1], "disk": disk, "deep": deep, "md": md,
                  "note": note, "outside": outside, "html": html, "reveal": reveal.reveal_command(md), "open": reveal.open_command(deep)},
                 ensure_ascii=False), flush=True)
try:
    sys.stdin.read()
finally:
    proc.shutdown()
    page.shutdown()
    shutil.rmtree(disk, ignore_errors=True)
    shutil.rmtree(door, ignore_errors=True)
