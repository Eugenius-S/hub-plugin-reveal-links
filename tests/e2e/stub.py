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
note = os.path.join(disk, "note.txt")
with open(note, "w", encoding="utf-8", newline="") as f:
    f.write("заметка\n")

launched, opened = [], []
reveal.Handler.launch = staticmethod(launched.append)
proc = reveal.serve(range(48760, 48790))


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
        if u.path == "/api/roots":
            return self.send(200, json.dumps([{"name": "proj", "path": os.path.join(disk, *DEEP[:3])}]), "application/json")
        if u.path == "/open":   # "Files": the stand only records that it was asked
            opened.append(urllib.parse.parse_qs(u.query).get("path", [""])[0])
            return self.send(200, "files", "text/plain; charset=utf-8")
        if u.path == "/launched":
            return self.send(200, json.dumps({"launched": launched, "opened": opened}), "application/json")
        return self.send(404, "no", "text/plain")


page = reveal.Server(("127.0.0.1", 0), Page)
for s in (proc, page):
    threading.Thread(target=s.serve_forever, daemon=True).start()
print(json.dumps({"page": page.server_address[1], "proc": proc.server_address[1], "disk": disk, "deep": deep, "md": md,
                  "note": note, "reveal": reveal.reveal_command(md), "open": reveal.open_command(deep)},
                 ensure_ascii=False), flush=True)
try:
    sys.stdin.read()
finally:
    proc.shutdown()
    page.shutdown()
    shutil.rmtree(disk, ignore_errors=True)
