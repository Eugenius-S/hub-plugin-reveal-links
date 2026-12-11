#!/usr/bin/env python3
"""The plugin's process: what the page cannot do by itself, on this computer only (it listens on 127.0.0.1).

- POST /check {items: [text, ...]}: for each text that starts with an absolute path (D:/..., D:\\..., ~/..., /...), the
  longest part of it that exists on the disk: {len, path, kind: file|dir} or null. The end of a path is found by the
  folders' own listings, not guessed by the text: a name with spaces, "!" or Cyrillic is a part of the path when such a
  file is there, and "file.md, check it" ends after "file.md".
- POST /grant {path, files_port}: a file inside the hub's "Files" roots -> {url: "/g/<id>/<path>"}, a one-time address
  for a new tab (the tab cannot send the key). GET /g/<id>/<path>: the file itself, as it is; a relative address inside
  an HTML file (an image next to it) resolves under the same id. An id is random and short-lived: it must be used within
  GRANT_FIRST seconds, then lives while used (GRANT_IDLE between requests, GRANT_MAX in all: a video seeks by ranges).
  An id gives its own file only; an HTML file's id also gives the files of the same roots (its pictures, styles). A file
  is opened first and checked after: where the system says the open file is (symlinks, junctions, ".." resolved) must be
  inside a root, compared by the folders' identity (device and file id), not by their names, and what is sent is read
  from that same open file.
- POST /open {path}: a folder opens in Explorer (Finder on Mac). What would run code (a Mac package such as .app, a
  file on any system) is only shown selected in its folder, never opened.
- POST /reveal {path} | {path, cwd} | {root, rel, files_port}: the file selected in its folder (Explorer, Finder).
- GET /hello: whether the process is alive (no CORS: for a check by hand, the page reads process.json).

Who gets answers: only the hub's page. Every start makes a new key and writes it with the port into process.json in the
plugin folder; the hub serves that file only to its own page (/ext/<plugin>/process.json, same origin, the hub checks
Host), and the page sends the key in the X-Reveal-Token header. Without the key (any other page on any localhost port,
any program, which knows the port range) POST /check, /grant, /reveal, /open and GET /roots answer 403 and do nothing.
The second layer: Origin and Host must be 127.0.0.1/localhost. A file goes out only by an id from /grant; the key is never
put into an address. Nothing runs through a shell: the path is a real existing absolute path."""
import atexit
import hmac
import json
import mimetypes
import os
import re
import secrets
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORTS = range(48731, 48739)   # the first free one; the page learns which from DOOR
HERE = os.path.dirname(os.path.abspath(__file__))
DOOR = "process.json"         # {port, token}: the hub serves it to its own page only (main.js findProcess)
HEADER = "X-Reveal-Token"
WIN = os.name == "nt"
MAC = sys.platform == "darwin"
FOLD = WIN or MAC             # names are case-insensitive there (only to find a path in a text: access goes by identity)
LOOP = ("127.0.0.1", "localhost", "[::1]", "::1")
LIST_TTL = 20                 # seconds a folder listing is kept
MAX_ITEMS, MAX_TEXT = 300, 2000
TEXT = {".md", ".markdown", ".txt", ".log", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".csv", ".tsv", ".ini", ".cfg",
        ".conf", ".env", ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".css", ".sh", ".ps1", ".bat", ".cmd",
        ".sql", ".xml", ".srt", ".vtt", ".rs", ".go", ".java", ".kt", ".swift", ".c", ".h", ".cpp", ".cs", ".rb", ".lua"}
SANDBOX = "sandbox allow-scripts allow-popups allow-forms allow-modals allow-downloads"
GRANT_FIRST, GRANT_IDLE, GRANT_MAX = 60, 600, 4 * 3600   # seconds: to the first use, between uses, in all
MAX_GRANTS = 500


def norm(name):
    return name.casefold() if FOLD else name


# ---- where a path in the text ends ----------------------------------------------------------------------------------
def start(text):
    """(base folder, index after it) for a text that starts with an absolute path, else None."""
    if text.startswith(("~/", "~\\" if WIN else "~/")):
        return os.path.expanduser("~"), 2
    if WIN:
        m = re.match(r"([A-Za-z]):[\\/]", text)
        return (m.group(1).upper() + ":\\", 3) if m else None
    return ("/", 1) if text.startswith("/") and not text.startswith("//") else None


_lists, _lock = {}, threading.Lock()


def names(folder):
    """The folder's entries, grouped by the first (folded) letter; a short cache: one reply has many paths in one folder."""
    now = time.monotonic()
    with _lock:
        got = _lists.get(folder)
        if got and now - got[0] < LIST_TTL:
            return got[1]
    groups = {}
    try:
        with os.scandir(folder) as it:
            for n, e in enumerate(it):
                if n >= 50000:
                    break
                groups.setdefault(norm(e.name[:1]), []).append(e.name)
    except OSError:
        groups = {}
    for g in groups.values():
        g.sort(key=len, reverse=True)   # the longest name first: "Ads" and "Ads 2" — "Ads 2" when the text says so
    with _lock:
        if len(_lists) > 2000:
            _lists.clear()
        _lists[folder] = (now, groups)
    return groups


# after "folder/": the start of a name ("x.md", ".hidden"), not the end of a sentence ("folder/, then", "folder/.")
NAME_GOES_ON = re.compile(r"[^\s,;:)\]}»\"'.]|\.\S")


def bounded(rest, n):
    """Does a name of length n end where the text's word ends: "file.md," yes, "file.mdx" or "file-v2" no."""
    if n == len(rest):
        return True
    c = rest[n]
    if c.isalnum() or c == "_":
        return False
    return not (c in ".-+@" and n + 1 < len(rest) and (rest[n + 1].isalnum() or rest[n + 1] == "_"))


def entry(folder, rest):
    """The longest entry of the folder the text starts with (its real name), or None."""
    if not rest:
        return None
    seps = "/\\" if WIN else "/"
    key = norm(rest)
    for name in names(folder).get(norm(rest[:1]), ()):
        if name in (".", "..") or any(s in name for s in seps):
            continue
        if key.startswith(norm(name)) and bounded(rest, len(name)):
            return name
    return None


def longest(text):
    """{len, path, kind} of the longest existing path at the start of the text, or None (also for a bare root)."""
    if not isinstance(text, str):
        return None
    text = text[:MAX_TEXT]
    st = start(text)
    if not st:
        return None
    cur, i = st
    best = None
    seps = "/\\" if WIN else "/"
    while True:
        name = entry(cur, text[i:])
        if not name:
            break
        cur, i = os.path.join(cur, name), i + len(name)
        isdir = os.path.isdir(cur)
        best = {"len": i, "path": cur, "kind": "dir" if isdir else "file"}
        if isdir and i < len(text) and text[i] in seps:
            i += 1
            continue
        return best
    # the text goes on past a folder into a name the folder does not have: the path it means does not exist, and a link
    # to only its folder would be a link to something else
    if best and best["kind"] == "dir" and i > best["len"] and NAME_GOES_ON.match(text, i):
        return None
    return best


# ---- opening ----------------------------------------------------------------------------------------------------------
def real_path(path):
    """An absolute existing path as the system knows it, or None."""
    if not isinstance(path, str) or not path or "\0" in path or '"' in path:
        return None
    path = os.path.expanduser(path)
    if not os.path.isabs(path) or (WIN and not re.match(r"[A-Za-z]:[\\/]", path)):   # no \\server\share
        return None
    path = os.path.normpath(path)
    return path if os.path.exists(path) else None


def files_roots(port):
    """The hub's "Files" roots (name -> folder) for a link of the feed (#/<root>/<path>); the same computer."""
    try:
        port = int(port)
        if not 1 <= port <= 65535:
            return {}
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/roots", timeout=3) as r:
            return {x["name"]: x["path"] for x in json.load(r) if isinstance(x, dict)}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def locate(body):
    """The real path a reveal is asked for: an absolute path, a relative one from the session folder, or a "Files" root
    and a path in it (only inside the root)."""
    path, cwd = body.get("path"), body.get("cwd")
    hit = real_path(path)
    if not hit and isinstance(path, str) and isinstance(cwd, str) and real_path(cwd):
        hit = real_path(os.path.join(cwd, path))
    if hit or not isinstance(body.get("root"), str):
        return hit
    folder = files_roots(body.get("files_port") or 8788).get(body["root"])
    if not folder or not isinstance(body.get("rel"), str):
        return None
    hit = real_path(os.path.join(folder, body["rel"]))
    return hit if hit and inside(hit, [folder]) else None


# ---- inside a root: by the folder itself, not by its name -------------------------------------------------------------
def ident(st):
    """(device, file id) of a stat result; None where the disk gives no id (0: some network drives), and then nothing
    counts as inside anything."""
    return (st.st_dev, st.st_ino) if st.st_ino else None


def root_ids(folders):
    """The identities of the roots (a root that is a link or a junction: of the folder it leads to)."""
    ids = set()
    for f in folders:
        if not isinstance(f, str) or not f:
            continue
        try:
            i = ident(os.stat(f))
        except (OSError, ValueError):
            continue
        if i:
            ids.add(i)
    return ids


def under(real, ids):
    """Is a real path (no links left in it) a root or inside one: it and its folders, up to the disk's root, compared
    with the roots by identity, not by name. A folder named like a root in another letter case on a case-sensitive disk
    is another folder; a link put in on the way is itself (lstat), not where it leads."""
    if not ids or not real:
        return False
    p = real
    while True:
        try:
            if ident(os.lstat(p)) in ids:
                return True
        except (OSError, ValueError):
            return False
        up = os.path.dirname(p)
        if up == p:
            return False
        p = up


def inside(path, folders):
    """Does the path, resolved (links, junctions, ".."), stay inside one of the folders."""
    try:
        real = os.path.realpath(path)
    except (OSError, ValueError):
        return False
    return under(real, root_ids(folders))


def fd_path(fd):
    """Where an open file is, as the system knows it (links and junctions resolved), or None."""
    try:
        if WIN:
            import ctypes
            import msvcrt
            from ctypes import wintypes
            final = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
            final.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
            final.restype = wintypes.DWORD
            size = 512
            while True:
                buf = ctypes.create_unicode_buffer(size)
                n = final(msvcrt.get_osfhandle(fd), buf, size, 0)
                if not n:
                    return None
                if n < size:
                    return buf.value   # \\?\D:\... or \\?\UNC\server\share\...: lstat and dirname take it as it is
                size = n + 1
        if MAC:
            import fcntl
            return os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0]) or None
        p = os.readlink(f"/proc/self/fd/{fd}")   # "... (deleted)": no such path, refused by the check
        return p if p.startswith("/") else None
    except (OSError, ValueError, AttributeError, ImportError):
        return None


def open_in(path, folders):
    """The file at the path, opened for reading, when it is a file inside one of the folders: (file, stat), or None.
    Opened first, checked after: the check is of the open file (where the system says it is, and that the file there is
    this one), and what is sent is read from it, so a link swapped in between a check and a read changes nothing."""
    path = real_path(path)
    ids = root_ids(folders)
    if not path or not ids:
        return None
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:   # Mac and Linux: the links resolved and the last name not a link any more (no FIFO waits: O_NONBLOCK)
        fd = os.open(path if WIN else os.path.realpath(path), flags)
    except (OSError, ValueError):
        return None
    try:
        st = os.fstat(fd)
        where = fd_path(fd)
        ok = (stat.S_ISREG(st.st_mode) and ident(st) is not None and under(where, ids)
              and ident(os.lstat(where)) == ident(st))
    except (OSError, ValueError):
        ok = False
    if not ok:
        os.close(fd)
        return None
    return os.fdopen(fd, "rb"), st


# ---- a file for a tab: one-time addresses -----------------------------------------------------------------------------
_grants, _glock = {}, threading.Lock()


def grant(path, roots, now=None):
    """An id for a file inside the roots, or None. The roots are kept with the id: a video's ranges do not ask the hub."""
    folders = [f for f in (roots or {}).values() if isinstance(f, str) and f]
    got = open_in(path, folders)
    if not got:
        return None
    got[0].close()
    now = time.monotonic() if now is None else now
    gid = secrets.token_urlsafe(24)
    with _glock:
        for k in [k for k, g in _grants.items() if not alive(g, now)]:
            del _grants[k]
        while len(_grants) >= MAX_GRANTS:
            del _grants[next(iter(_grants))]
        _grants[gid] = {"file": ident(got[1]), "html": os.path.splitext(path)[1].lower() in (".html", ".htm"),
                        "roots": folders, "made": now, "used": None}
    return gid


def alive(g, now):
    if now - g["made"] > GRANT_MAX:
        return False
    return now - g["made"] <= GRANT_FIRST if g["used"] is None else now - g["used"] <= GRANT_IDLE


def granted(gid, path, now=None):
    """The file an id gives for this path, opened: (file, stat), or None. The id's own file (the same file on the disk,
    not the same name), or for an HTML file's id a file of its roots. The caller sends it from this file and closes it."""
    now = time.monotonic() if now is None else now
    with _glock:
        g = _grants.get(gid)
        if not g or not alive(g, now):
            _grants.pop(gid, None)
            return None
    got = open_in(path, g["roots"])
    if not got:
        return None
    if ident(got[1]) != g["file"] and not g["html"]:
        got[0].close()
        return None
    with _glock:
        g["used"] = now
    return got


# ---- opening ----------------------------------------------------------------------------------------------------------
def runs_code(path):
    """Would the system's "open" run something here instead of showing a folder: anything not a folder, and on a Mac a
    package (a folder with an extension: .app, .pkg, .workflow, .prefPane ... — Finder opens it as an app or installer)."""
    if not os.path.isdir(path):
        return True
    if MAC:
        name = os.path.basename(os.path.normpath(path))
        return bool(os.path.splitext(name)[1]) or os.path.exists(os.path.join(path, "Contents", "Info.plist"))
    return False


def reveal_command(path):
    """The file selected in its folder. Windows: a string — Explorer wants /select,"path" with the quotes around the path
    alone (a list quotes the whole "/select,path" and Explorer opens Documents); a path never has a quote in it."""
    if WIN:
        return f'explorer /select,"{path}"'
    return ["open", "-R", path] if MAC else ["xdg-open", os.path.dirname(path)]


def open_command(path):
    """A folder opened in the file manager; what would run code is only shown selected (reveal_command)."""
    if runs_code(path):
        return reveal_command(path)
    if WIN:
        return f'explorer "{path}"'
    return ["open", path] if MAC else ["xdg-open", path]


def launch(cmd):
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True)


# ---- the server -------------------------------------------------------------------------------------------------------
def loopback(hostport):
    """Is "host:port" (a Host header, an Origin's netloc) this computer: a site that resolves its name to 127.0.0.1 has
    its own name here, and gets nothing."""
    host = (hostport or "").rsplit(":", 1)[0] if not (hostport or "").startswith("[") else hostport.split("]")[0] + "]"
    return host in LOOP


class Handler(BaseHTTPRequestHandler):
    server_version = "reveal-links"
    launch = staticmethod(launch)   # tests replace it
    ok = False                      # this request passed trusted(): its answers carry the CORS header

    def log_message(self, *a):
        pass

    def origin_ok(self):
        o = urllib.parse.urlsplit(self.headers.get("Origin") or "")
        return o.scheme == "http" and loopback(o.netloc)

    def key_ok(self):
        """The request carries this start's key: it comes from the hub's page (the only one the hub gives the key to)."""
        token = getattr(self.server, "token", "")
        got = self.headers.get(HEADER) or ""
        return bool(token) and hmac.compare_digest(got.encode(), token.encode())

    def trusted(self):
        """The hub's page: this computer's Host and Origin, and the key."""
        return loopback(self.headers.get("Host")) and self.origin_ok() and self.key_ok()

    def reply(self, code, body, extra=None, cors=False):
        """cors: the page may read the answer (the trusted page, or a preflight of this computer's page); a refused
        request gets no CORS header, so another page learns nothing from it."""
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Vary", "Origin")
        if (cors or self.ok) and self.origin_ok():
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        """A preflight carries no header values, so the key is checked on the request itself; another site's preflight
        is refused here already."""
        if not loopback(self.headers.get("Host")) or not self.origin_ok():
            return self.reply(403, {"error": "forbidden"})
        self.reply(204, {}, {"Access-Control-Allow-Methods": "POST, GET",
                             "Access-Control-Allow-Headers": f"Content-Type, {HEADER}",
                             "Access-Control-Max-Age": "600"}, cors=True)

    def do_POST(self):
        if not self.trusted():   # nothing is checked or opened before this
            return self.reply(403, {"error": "forbidden"})
        self.ok = True
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(n, 1 << 20)) or b"{}") if n <= 1 << 20 else None
        except (ValueError, OSError):
            body = None
        if not isinstance(body, dict):
            return self.reply(400, {"error": "bad request"})
        route = self.path.split("?")[0]
        if route == "/check":
            items = body.get("items")
            if not isinstance(items, list):
                return self.reply(400, {"error": "bad request"})
            return self.reply(200, {"items": [longest(x) for x in items[:MAX_ITEMS]]})
        if route == "/grant":   # a file for a tab: only inside "Files", by an id, never by the key in an address
            gid = grant(body.get("path"), files_roots(body.get("files_port") or 8788))
            if not gid:
                return self.reply(404, {"error": "not found"})
            path = real_path(body["path"])
            rel = "/".join(urllib.parse.quote(s, safe="") for s in re.split(r"[\\/]+", path) if s)
            return self.reply(200, {"url": f"/g/{gid}/{rel}"})
        if route in ("/reveal", "/open"):
            path = locate(body)
            if not path:
                return self.reply(404, {"error": "not found"})
            if route == "/open" and not os.path.isdir(path):
                return self.reply(400, {"error": "not a folder"})
            try:
                self.launch(reveal_command(path) if route == "/reveal" else open_command(path))
            except OSError as e:
                return self.reply(500, {"error": str(e)})
            return self.reply(200, {"ok": True})
        self.reply(404, {"error": "not found"})

    def do_GET(self):
        if not loopback(self.headers.get("Host")):
            return self.reply(403, {"error": "forbidden"})
        route = urllib.parse.urlsplit(self.path).path
        if route == "/hello":
            return self.reply(200, {"plugin": "reveal-links", "os": "windows" if WIN else "mac" if MAC else "linux"})
        if route == "/roots":   # the "Files" roots, for the feed's links #/<root>/<path> (the page cannot ask Files itself)
            if not self.trusted():
                return self.reply(403, {"error": "forbidden"})
            self.ok = True
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            return self.reply(200, {"roots": files_roots((q.get("files_port") or ["8788"])[0])})
        m = re.fullmatch(r"/g/([A-Za-z0-9_-]{16,64})/(.+)", route)
        if not m:   # also the old /f/<path>: a file goes out by an id only
            return self.reply(404, {"error": "not found"})
        rel = urllib.parse.unquote(m.group(2))
        path = rel if WIN else "/" + rel
        got = granted(m.group(1), path)
        if not got:
            return self.reply(404, {"error": "not found"})
        with got[0] as f:
            self.send_file(path, f, got[1].st_size)

    def send_file(self, path, f, size):
        """The open, checked file (granted), a range of it too: no second open by the path."""
        ext = os.path.splitext(path)[1].lower()
        kind = "text/plain; charset=utf-8" if ext in TEXT else mimetypes.guess_type(path)[0] or "application/octet-stream"
        if kind.startswith("text/html"):
            kind = "text/html; charset=utf-8"
        start, end, code = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if m and size and (m.group(1) or m.group(2)):
            if m.group(1):
                start, end = int(m.group(1)), min(int(m.group(2) or size - 1), size - 1)
            else:
                start = max(0, size - int(m.group(2)))
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(end - start + 1 if size else 0))
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if ext != ".pdf":   # the browser's PDF viewer does not open in a sandbox
            self.send_header("Content-Security-Policy", SANDBOX)
        self.end_headers()
        if not size:
            return
        try:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(left, 1 << 16))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)
        except (OSError, ConnectionError):
            pass


class Server(ThreadingHTTPServer):
    # Windows: SO_REUSEADDR lets a second socket take a port that is in use, so "the first free port" would not be one;
    # the exclusive flag keeps a port another program listens on away from us
    allow_reuse_address = not WIN
    daemon_threads = True

    def server_bind(self):
        if WIN and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):   # a tab closed mid-answer is not news for the log
            super().handle_error(request, client_address)


def write_door(folder, port, token):
    """DOOR in the folder, whole or not at all (a page never reads half of it); on Mac and Linux only for its owner.
    -> the path, or None when the folder is read-only (the page then works as without the process)."""
    path = os.path.join(folder, DOOR)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"port": port, "token": token}, f)
        os.replace(tmp, path)
        return path
    except OSError as e:
        print(f"reveal-links: cannot write {path}: {e}", file=sys.stderr, flush=True)
        try:
            os.remove(tmp)
        except OSError:
            pass
        return None


def drop_door(path, token):
    """The key file goes away with the process, if it is still this start's."""
    try:
        with open(path, encoding="utf-8") as f:
            if json.load(f).get("token") == token:
                os.remove(path)
    except (OSError, ValueError, AttributeError):
        pass


def serve(ports=PORTS, door=None):
    """The first free port of the range with a new key; door: the folder for DOOR (None: no file). None free — None
    (the page then works as without the process)."""
    for port in ports:
        try:
            srv = Server(("127.0.0.1", port), Handler)
        except OSError:
            continue
        srv.token = secrets.token_urlsafe(32)
        srv.door = write_door(door, port, srv.token) if door else None
        return srv
    return None


def main():
    srv = serve(door=HERE)
    if not srv:
        print(f"reveal-links: ports {PORTS.start}-{PORTS.stop - 1} are taken", file=sys.stderr, flush=True)
        time.sleep(300)   # not a restart every minute: hub-up starts it again after this
        return 1
    if srv.door:
        atexit.register(drop_door, srv.door, srv.token)
    print(f"reveal-links: 127.0.0.1:{srv.server_address[1]}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
