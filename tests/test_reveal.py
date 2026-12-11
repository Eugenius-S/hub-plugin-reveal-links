"""reveal.py: where a path in the text ends, who gets answers, the file as it is, a reveal without a real window.
Run: python -m unittest discover -s tests"""
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import reveal  # noqa: E402

DEEP = ["!!Work", "!!! Design", "!Проекты", "Студия", "Ads", "Demo Video", "Script"]


class Disk(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.deep = os.path.join(self.root, *DEEP)
        os.makedirs(self.deep)
        os.makedirs(os.path.join(self.root, *DEEP[:5], "Demo"))   # "Demo" next to "Demo Video": the text decides which
        self.md = os.path.join(self.deep, "scenario-v3.md")
        with open(self.md, "w", encoding="utf-8", newline="") as f:
            f.write("# Сценарий\nтекст\n")
        reveal._lists.clear()

    def tearDown(self):
        self.tmp.cleanup()


class Longest(Disk):
    def test_a_path_with_spaces_bang_and_cyrillic_ends_where_the_file_does(self):
        for sep in ("/", "\\") if reveal.WIN else ("/",):
            p = self.md.replace("\\", sep) if sep == "/" else self.md
            hit = reveal.longest(p + ", проверь его")
            self.assertEqual(hit["len"], len(p), sep)
            self.assertEqual(os.path.normcase(hit["path"]), os.path.normcase(self.md))
            self.assertEqual(hit["kind"], "file")

    def test_a_sentence_dot_after_the_name_is_not_a_part_of_it(self):
        p = self.md.replace("\\", "/")
        self.assertEqual(reveal.longest(p + ". Дальше")["len"], len(p))

    def test_a_longer_name_in_the_text_is_not_the_shorter_file(self):
        p = self.md.replace("\\", "/")
        # "scenario-v3.mdx" does not exist: no link, not even to its folder (that would be a link to something else)
        self.assertIsNone(reveal.longest(p + "x"))
        self.assertIsNone(reveal.longest(p[:-3] + "-old.md"))
        folder = self.deep.replace("\\", "/")
        for tail in ("/", "/, дальше", "/. Дальше", " и всё"):
            hit = reveal.longest(folder + tail)
            self.assertEqual((os.path.normcase(hit["path"]), hit["kind"]), (os.path.normcase(self.deep), "dir"), tail)

    def test_the_folder_with_a_space_wins_over_its_prefix_when_the_text_says_so(self):
        p = os.path.join(self.root, *DEEP[:5]).replace("\\", "/")
        self.assertTrue(reveal.longest(p + "/Demo Video")["path"].endswith("Demo Video"))
        self.assertTrue(reveal.longest(p + "/Demo и ещё")["path"].endswith("Demo"))

    def test_nothing_that_exists_is_null_and_a_bare_root_is_not_a_path(self):
        self.assertIsNone(reveal.longest(self.root.replace("\\", "/") + "/нет такой папки/x.md"))
        self.assertIsNone(reveal.longest(self.root.replace("\\", "/") + "/.нет"))
        free = next((f"{d}:/" for d in "QWXYZ" if not os.path.exists(f"{d}:/")), None) if reveal.WIN else "/нет-такой-папки/"
        if free:
            self.assertIsNone(reveal.longest(free + "x.md"))
        self.assertIsNone(reveal.longest("D:/" if reveal.WIN else "/"))
        self.assertIsNone(reveal.longest("слово без пути"))
        self.assertIsNone(reveal.longest(None))

    @unittest.skipUnless(reveal.FOLD, "case-insensitive file systems only")
    def test_case_does_not_matter_where_the_disk_ignores_it(self):
        p = self.md.replace("\\", "/")
        hit = reveal.longest(p.upper())
        self.assertEqual(os.path.normcase(hit["path"]), os.path.normcase(self.md))

    def test_home_shortcut(self):
        home = os.path.expanduser("~")
        names = [e for e in os.listdir(home) if not e.startswith(".")][:1]
        if not names:
            self.skipTest("empty home")
        hit = reveal.longest(f"~/{names[0]}")
        self.assertEqual(os.path.normcase(hit["path"]), os.path.normcase(os.path.join(home, names[0])))


class Locate(Disk):
    def test_absolute_relative_and_root_paths(self):
        self.assertEqual(reveal.locate({"path": self.md}), os.path.normpath(self.md))
        self.assertEqual(reveal.locate({"path": "scenario-v3.md", "cwd": self.deep}), os.path.normpath(self.md))
        rel = "/".join(DEEP[3:]) + "/scenario-v3.md"
        old = reveal.files_roots
        reveal.files_roots = lambda port: {"proj": os.path.join(self.root, *DEEP[:3])}
        try:
            self.assertEqual(reveal.locate({"path": "x", "root": "proj", "rel": rel}), os.path.normpath(self.md))
            self.assertIsNone(reveal.locate({"path": "x", "root": "proj", "rel": "../../../" + "/".join(DEEP) + "/x"}))
            self.assertIsNone(reveal.locate({"path": "x", "root": "other", "rel": rel}))
        finally:
            reveal.files_roots = old

    def test_quotes_and_relative_paths_without_a_folder_are_refused(self):
        self.assertIsNone(reveal.locate({"path": 'a" & calc'}))
        self.assertIsNone(reveal.locate({"path": "scenario-v3.md"}))
        self.assertIsNone(reveal.locate({"path": 5}))

    def test_commands_are_built_without_a_shell(self):
        cmd = reveal.reveal_command(self.md)
        if reveal.WIN:
            self.assertEqual(cmd, f'explorer /select,"{self.md}"')
        elif reveal.MAC:
            self.assertEqual(cmd, ["open", "-R", self.md])

    def as_os(self, os_name):
        """open_command as on another system (the flags only: the paths are this disk's)."""
        old = reveal.WIN, reveal.MAC
        reveal.WIN, reveal.MAC = os_name == "windows", os_name == "mac"
        self.addCleanup(lambda: setattr(reveal, "WIN", old[0]) or setattr(reveal, "MAC", old[1]))

    def test_a_mac_package_is_shown_not_opened(self):
        """`open Foo.app` starts the app; any folder with an extension (.app, .pkg, .workflow ...) or with
        Contents/Info.plist is a package to Finder: it is only shown selected."""
        app = os.path.join(self.root, "Calc.app")
        os.makedirs(os.path.join(app, "Contents"))
        bundle = os.path.join(self.root, "NoExt")
        os.makedirs(os.path.join(bundle, "Contents"))
        open(os.path.join(bundle, "Contents", "Info.plist"), "w").close()
        self.as_os("mac")
        for p in (app, os.path.join(self.root, "x.workflow"), bundle):
            os.makedirs(p, exist_ok=True)
            self.assertEqual(reveal.open_command(p), ["open", "-R", p], p)
        self.assertEqual(reveal.open_command(self.deep), ["open", self.deep])   # a plain folder opens

    def test_a_file_is_never_opened_by_the_system_only_shown(self):
        """On every system "open" of a file runs it when it is a program (.exe, .lnk, .bat, .ps1, .msi; an executable on
        Linux): open_command gives a file only the reveal."""
        for name in ("run.exe", "go.lnk", "x.bat", "x.cmd", "x.ps1", "x.vbs", "setup.msi", "tool.sh"):
            p = os.path.join(self.root, name)
            open(p, "w").close()
            for system, want in (("windows", f'explorer /select,"{p}"'), ("mac", ["open", "-R", p]),
                                 ("linux", ["xdg-open", self.root])):
                self.as_os(system)
                self.assertEqual(reveal.open_command(p), want, (system, name))
        self.as_os("windows")
        self.assertEqual(reveal.open_command(self.deep), f'explorer "{self.deep}"')
        self.as_os("linux")
        self.assertEqual(reveal.open_command(self.deep), ["xdg-open", self.deep])


def link(at, to):
    """A folder link that leads out: a junction on Windows (no admin rights needed), a symlink elsewhere."""
    if os.name == "nt":
        import subprocess
        subprocess.run(["cmd", "/c", "mklink", "/J", at, to], check=True, capture_output=True)
    else:
        os.symlink(to, at)


def gives(gid, path, now=None):
    """What an id gives for a path: the bytes a tab would get, or None (granted opens the file; this closes it)."""
    got = reveal.granted(gid, path, now=now)
    if not got:
        return None
    if isinstance(got, str):   # 1.5.2 gave a path to open again
        with open(got, "rb") as f:
            return f.read()
    with got[0] as f:
        return f.read()


class Grants(Disk):
    """A file for a tab goes out only inside the "Files" roots and by an id."""
    def setUp(self):
        super().setUp()
        self.proj = os.path.join(self.root, *DEEP[:3])
        self.secret_dir = os.path.join(self.root, "secret")
        os.makedirs(self.secret_dir)
        self.secret = os.path.join(self.secret_dir, "id_rsa")
        with open(self.secret, "w") as f:
            f.write("KEY")
        self.roots = {"proj": self.proj}
        reveal._grants.clear()

    def test_only_inside_a_root(self):
        self.assertTrue(reveal.grant(self.md, self.roots))
        self.assertIsNone(reveal.grant(self.secret, self.roots))
        self.assertIsNone(reveal.grant(self.secret, {}))
        self.assertIsNone(reveal.grant(self.deep, self.roots))   # a folder is not a file
        # "..": out of the root by the text
        self.assertIsNone(reveal.grant(os.path.join(self.proj, "..", "..", "..", "secret", "id_rsa"), self.roots))

    def test_a_link_out_of_the_root_is_followed_before_the_check(self):
        out = os.path.join(self.proj, "out")
        link(out, self.secret_dir)
        self.assertTrue(os.path.isfile(os.path.join(out, "id_rsa")))
        self.assertIsNone(reveal.grant(os.path.join(out, "id_rsa"), self.roots))
        # a root that is itself a link: its real folder counts
        alias = os.path.join(self.root, "alias")
        link(alias, self.proj)
        self.assertTrue(reveal.grant(os.path.join(alias, *DEEP[3:], "scenario-v3.md"), {"p": alias}))
        self.assertTrue(reveal.grant(self.md, {"p": alias}))

    @unittest.skipUnless(reveal.FOLD, "case-insensitive file systems only")
    def test_the_case_of_a_path_does_not_matter_where_the_disk_ignores_it(self):
        gid = reveal.grant(self.md.upper(), self.roots)
        self.assertTrue(gid)
        self.assertTrue(gives(gid, self.md))
        self.assertIsNone(reveal.grant(self.secret.upper(), {"p": self.proj.lower()}))

    def test_an_id_gives_its_own_file_and_an_html_one_its_roots(self):
        gid = reveal.grant(self.md, self.roots)
        other = os.path.join(self.deep, "pic.png")
        open(other, "w").close()
        self.assertEqual(gives(gid, self.md), "# Сценарий\nтекст\n".encode())
        self.assertIsNone(gives(gid, other))   # a .md id gives no neighbour
        page = os.path.join(self.deep, "page.html")
        open(page, "w").close()
        hid = reveal.grant(page, self.roots)
        self.assertEqual(gives(hid, other), b"")       # an HTML file's picture
        self.assertIsNone(gives(hid, self.secret))   # but nothing out of the roots
        self.assertIsNone(gives("made-up-id-0000000000", self.md))

    def test_a_folder_named_like_the_root_in_another_case_is_another_folder(self):
        """A case-sensitive disk (a Mac volume can be one) keeps <dir>/files and <dir>/Files apart. Simulated here: the
        system names the outside folder <dir>/files, as such a disk would; only the folders' identity tells them apart."""
        root = os.path.join(self.root, "Files")
        other = os.path.join(self.root, "other", "files")
        os.makedirs(root)
        os.makedirs(other)
        ok = os.path.join(root, "ok.txt")
        secret = os.path.join(other, "secret.txt")
        for p, text in ((ok, "OK"), (secret, "KEY")):
            with open(p, "w") as f:
                f.write(text)
        twin = os.path.join(self.root, "files")
        real = os.path.realpath

        def realpath(p, *a, **k):
            r = real(p, *a, **k)
            return twin + r[len(other):] if os.path.normcase(r).startswith(os.path.normcase(other)) else r

        with mock.patch("os.path.realpath", realpath), mock.patch.object(reveal, "FOLD", True):
            self.assertIsNone(reveal.grant(secret, {"f": root}))
            self.assertFalse(reveal.inside(secret, [root]))
            self.assertTrue(reveal.grant(ok, {"f": root}))

    def test_on_a_case_sensitive_disk_the_folder_itself_counts(self):
        root, twin = os.path.join(self.root, "Files"), os.path.join(self.root, "files")
        os.makedirs(root)
        try:
            os.makedirs(twin)
        except FileExistsError:
            self.skipTest("this disk ignores case")
        secret = os.path.join(twin, "secret.txt")
        with open(secret, "w") as f:
            f.write("KEY")
        with mock.patch.object(reveal, "FOLD", True):   # the Mac's rule, on a disk that keeps the case
            self.assertIsNone(reveal.grant(secret, {"f": root}))
            self.assertFalse(reveal.inside(secret, [root]))

    def test_no_file_id_no_file(self):
        """A disk that gives no file id (some network drives): nothing can be told inside, nothing goes out."""
        real = os.stat

        def no_id(p, *a, **k):
            st = real(p, *a, **k)
            return os.stat_result(st[:1] + (0,) + st[2:])

        with mock.patch("os.stat", no_id), mock.patch("os.lstat", no_id), mock.patch("os.fstat", no_id):
            self.assertIsNone(reveal.grant(self.md, self.roots))
            self.assertFalse(reveal.inside(self.md, [self.proj]))

    def test_an_id_is_short_lived(self):
        gid = reveal.grant(self.md, self.roots, now=1000)
        self.assertIsNone(gives(gid, self.md, now=1000 + reveal.GRANT_FIRST + 1))   # never opened in time
        gid = reveal.grant(self.md, self.roots, now=2000)
        self.assertTrue(gives(gid, self.md, now=2030))                       # opened
        self.assertTrue(gives(gid, self.md, now=2030 + reveal.GRANT_IDLE - 1))   # a video seeks later
        self.assertIsNone(gives(gid, self.md, now=2030 + 2 * reveal.GRANT_IDLE))   # left alone too long
        gid = reveal.grant(self.md, self.roots, now=5000)
        t = 5000
        while t < 5000 + reveal.GRANT_MAX:
            t += reveal.GRANT_IDLE - 1
            got = gives(gid, self.md, now=t)
        self.assertIsNone(got)   # used all the time, still not forever


class Server(Disk):
    def setUp(self):
        super().setUp()
        self.launched = []
        reveal.Handler.launch = staticmethod(self.launched.append)
        self.door = tempfile.TemporaryDirectory()
        self.srv = reveal.serve(range(48760, 48790), door=self.door.name)
        self.port = self.srv.server_address[1]
        with open(os.path.join(self.door.name, reveal.DOOR), encoding="utf-8") as f:
            self.key = json.load(f)
        self.PAGE = {"Origin": "http://127.0.0.1:8787", reveal.HEADER: self.key.get("token", "")}
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.door.cleanup()
        reveal.Handler.launch = staticmethod(reveal.launch)
        super().tearDown()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": f"127.0.0.1:{self.port}", **(headers or {})}
        data = json.dumps(body).encode() if body is not None else None
        if data:
            h["Content-Type"] = "application/json"
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        out = r.status, dict(r.getheaders()), r.read()
        c.close()
        return out

    def url(self, path, prefix="/f/"):
        from urllib.parse import quote
        return prefix + "/".join(quote(s, safe="") for s in path.replace("\\", "/").split("/") if s)

    def roots(self, roots):
        old = reveal.files_roots
        reveal.files_roots = lambda port: roots
        self.addCleanup(setattr, reveal, "files_roots", old)

    def grant(self, path, headers=None):
        """-> (status, the tab's address or None)."""
        code, _, body = self.req("POST", "/grant", {"path": path, "files_port": 1}, self.PAGE if headers is None else headers)
        return code, json.loads(body).get("url") if code == 200 else None

    def test_hello_and_the_port_after_a_taken_one(self):
        code, _, body = self.req("GET", "/hello")
        self.assertEqual((code, json.loads(body)["plugin"]), (200, "reveal-links"))
        other = reveal.serve(range(self.port, self.port + 5))
        try:
            self.assertNotEqual(other.server_address[1], self.port)
        finally:
            other.server_close()

    def test_check_answers_this_computers_page_only(self):
        item = self.md.replace("\\", "/") + " — готово"
        code, h, body = self.req("POST", "/check", {"items": [item, "/нет/такого"]}, self.PAGE)
        self.assertEqual(code, 200)
        self.assertEqual(h.get("Access-Control-Allow-Origin"), "http://127.0.0.1:8787")
        got = json.loads(body)["items"]
        self.assertEqual(got[0]["len"], len(self.md))
        self.assertIsNone(got[1])
        for headers in ({"Origin": "https://evil.example"}, {}, {"Origin": "http://127.0.0.1.evil.example:8787"}):
            self.assertEqual(self.req("POST", "/check", {"items": [item]}, headers)[0], 403, headers)
        # DNS rebinding: a foreign name that resolves to 127.0.0.1 gets nothing even "same-origin"
        self.assertEqual(self.req("POST", "/check", {"items": [item]},
                                  {**self.PAGE, "Host": f"evil.example:{self.port}"})[0], 403)
        self.assertEqual(self.req("OPTIONS", "/check", None, {"Origin": "https://evil.example"})[0], 403)
        code, h, _ = self.req("OPTIONS", "/check", None, {"Origin": "http://127.0.0.1:8787"})
        self.assertEqual(code, 204)
        self.assertIn(reveal.HEADER, h["Access-Control-Allow-Headers"])

    def test_the_file_as_it_is_with_a_range(self):
        self.roots({"proj": self.root})
        code, u = self.grant(self.md)
        self.assertEqual(code, 200)
        self.assertTrue(u.startswith("/g/"))
        self.assertNotIn(self.key["token"], u)   # the key is never in an address
        code, h, body = self.req("GET", u)
        self.assertEqual(code, 200)
        self.assertEqual(h["Content-Type"], "text/plain; charset=utf-8")
        self.assertIn("sandbox", h["Content-Security-Policy"])
        self.assertEqual(body.decode("utf-8"), "# Сценарий\nтекст\n")
        code, h, body = self.req("GET", u, None, {"Range": "bytes=2-5"})
        self.assertEqual((code, h["Content-Range"]), (206, f"bytes 2-5/{os.path.getsize(self.md)}"))
        self.assertEqual(len(body), 4)
        self.assertEqual(self.grant(self.deep)[0], 404)   # a folder is not a file
        self.assertEqual(self.grant(self.md + "x")[0], 404)
        self.assertEqual(self.req("GET", u, None, {"Host": f"evil.example:{self.port}"})[0], 403)

    def test_no_file_by_its_path_without_the_key(self):
        """Any program of this computer (curl: no Sec-Fetch-Site, no Origin) gets no file by its path, not even one in a
        root: ~/.ssh and .env stay closed."""
        self.roots({"proj": self.root})
        for headers in ({}, {"Sec-Fetch-Site": "none"}, {"Sec-Fetch-Site": "same-origin"},
                        {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}):
            code, _, body = self.req("GET", self.url(self.md), None, headers)
            self.assertNotEqual(code, 200, headers)
            self.assertNotIn("Сценарий".encode(), body)
            self.assertNotEqual(self.req("GET", self.url(self.md, "/g/" + "A" * 32 + "/"), None, headers)[0], 200)
        for h in ({}, {"Origin": "http://localhost:3000"}, {"Origin": "http://localhost:3000", reveal.HEADER: "wrong"}):
            self.assertEqual(self.grant(self.md, h)[0], 403, h)

    def test_a_file_out_of_the_roots_gets_no_address(self):
        secret_dir = os.path.join(self.root, "secret")
        os.makedirs(secret_dir)
        secret = os.path.join(secret_dir, ".env")
        with open(secret, "w") as f:
            f.write("TOKEN=1")
        proj = os.path.join(self.root, *DEEP[:3])
        self.roots({"proj": proj})
        self.assertEqual(self.grant(self.md)[0], 200)
        self.assertEqual(self.grant(secret)[0], 404)
        self.assertEqual(self.grant(os.path.join(proj, "..", "..", "..", "secret", ".env"))[0], 404)
        link(os.path.join(proj, "out"), secret_dir)
        self.assertEqual(self.grant(os.path.join(proj, "out", ".env"))[0], 404)
        # an id of a .md file does not open another file by its path, even in the same root
        _, u = self.grant(self.md)
        gid = u.split("/")[2]
        self.assertEqual(self.req("GET", self.url(secret, f"/g/{gid}/"))[0], 404)
        self.assertEqual(self.req("GET", f"/g/{gid}/" + "/".join([".."] * 12) + self.url(secret, "/"))[0], 404)
        self.roots({})   # the hub's "Files" not reachable: nothing goes out
        self.assertEqual(self.grant(self.md)[0], 404)

    def test_a_link_swapped_in_after_the_check_gives_nothing_more(self):
        """The file is opened before it is checked and sent from that open file: a folder swapped for a link out of the
        root between the check and the read (by anyone who can write in the root) leads nowhere."""
        proj = os.path.join(self.root, "proj")
        sub = os.path.join(proj, "sub")
        outside = os.path.join(self.root, "outside")
        os.makedirs(sub)
        os.makedirs(outside)
        for folder, text in ((sub, "PUBLIC"), (outside, "SECRET")):
            with open(os.path.join(folder, "a.txt"), "w") as f:
                f.write(text)
        self.roots({"proj": proj})
        code, u = self.grant(os.path.join(sub, "a.txt"))
        self.assertEqual(code, 200)
        checked = reveal.granted

        def swap_after(*a, **k):
            got = checked(*a, **k)
            try:
                os.rename(sub, sub + "-old")
                link(sub, outside)
            except OSError:   # Windows: the folder of an open file cannot be moved at all
                pass
            return got

        with mock.patch.object(reveal, "granted", swap_after):
            code, _, body = self.req("GET", u)
            _, _, ranged = self.req("GET", u, None, {"Range": "bytes=0-2"})
        self.assertNotIn(b"SECRET", body + ranged)
        self.assertEqual((code, body), (200, b"PUBLIC"))

    def test_reveal_and_open_launch_the_file_manager(self):
        self.assertEqual(self.req("POST", "/reveal", {"path": self.md}, self.PAGE)[0], 200)
        self.assertEqual(self.launched, [reveal.reveal_command(os.path.normpath(self.md))])
        self.assertEqual(self.req("POST", "/open", {"path": self.deep}, self.PAGE)[0], 200)
        self.assertEqual(self.launched[-1], reveal.open_command(os.path.normpath(self.deep)))
        self.assertEqual(self.req("POST", "/open", {"path": self.md}, self.PAGE)[0], 400)   # a file opens in the browser
        self.assertEqual(self.req("POST", "/reveal", {"path": self.md + "x"}, self.PAGE)[0], 404)
        self.assertEqual(self.req("POST", "/reveal", {"path": self.md}, {"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(len(self.launched), 2)

    def test_the_door_file_names_this_process_and_its_key(self):
        self.assertEqual(self.key["port"], self.port)
        self.assertGreaterEqual(len(self.key["token"]), 32)
        other = reveal.serve(range(self.port + 1, self.port + 20), door=self.door.name)
        try:   # every start has its own key: an old one opens nothing
            with open(os.path.join(self.door.name, reveal.DOOR), encoding="utf-8") as f:
                self.assertNotEqual(json.load(f)["token"], self.key["token"])
        finally:
            other.server_close()

    def test_a_page_without_the_key_gets_403_and_nothing_happens(self):
        """Any page of this computer (another app on another localhost port) knows the port range: without the key it
        neither probes paths nor opens windows, and its 403 carries no CORS header it could read."""
        item = self.md.replace("\\", "/")
        local = {"Origin": "http://localhost:3000"}
        for key in (None, "", "wrong", self.key["token"][:-1] + "x"):
            h = dict(local, **({reveal.HEADER: key} if key is not None else {}))
            for route, body in (("/check", {"items": [item]}), ("/reveal", {"path": self.md}),
                                ("/open", {"path": self.deep}), ("/grant", {"path": self.md})):
                code, hdrs, out = self.req("POST", route, body, h)
                self.assertEqual(code, 403, (route, key))
                self.assertNotIn("Access-Control-Allow-Origin", hdrs)
                self.assertNotIn(b"len", out)
            self.assertEqual(self.req("GET", "/roots?files_port=1", None, h)[0], 403, key)
        self.assertEqual(self.launched, [])
        # the key from a foreign site is still refused: Origin and Host stay the second layer
        for h in ({"Origin": "https://evil.example", reveal.HEADER: self.key["token"]},
                  {**self.PAGE, "Host": f"evil.example:{self.port}"}):
            self.assertEqual(self.req("POST", "/reveal", {"path": self.md}, h)[0], 403)
        self.assertEqual(self.launched, [])
        # the hub page with the key: as before
        self.assertEqual(self.req("POST", "/check", {"items": [item]}, self.PAGE)[0], 200)
        self.assertEqual(self.req("GET", "/roots?files_port=1", None, self.PAGE)[0], 200)


if __name__ == "__main__":
    unittest.main()
