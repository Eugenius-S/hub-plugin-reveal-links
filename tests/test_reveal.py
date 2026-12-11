"""reveal.py: where a path in the text ends, who gets answers, the file as it is, a reveal without a real window.
Run: python -m unittest discover -s tests"""
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest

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

    def url(self, path):
        from urllib.parse import quote
        return "/f/" + "/".join(quote(s, safe="") for s in path.replace("\\", "/").split("/") if s)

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
        code, h, body = self.req("GET", self.url(self.md), None, {"Sec-Fetch-Site": "same-site"})
        self.assertEqual(code, 200)
        self.assertEqual(h["Content-Type"], "text/plain; charset=utf-8")
        self.assertIn("sandbox", h["Content-Security-Policy"])
        self.assertEqual(body.decode("utf-8"), "# Сценарий\nтекст\n")
        code, h, body = self.req("GET", self.url(self.md), None, {"Range": "bytes=2-5"})
        self.assertEqual((code, h["Content-Range"]), (206, f"bytes 2-5/{os.path.getsize(self.md)}"))
        self.assertEqual(len(body), 4)
        self.assertEqual(self.req("GET", self.url(self.deep))[0], 404)   # a folder is not a file
        self.assertEqual(self.req("GET", self.url(self.md + "x"))[0], 404)

    def test_another_site_cannot_load_or_embed_a_file_but_may_open_it(self):
        u = self.url(self.md)
        no = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"}
        self.assertEqual(self.req("GET", u, None, no)[0], 403)
        self.assertEqual(self.req("GET", u, None, {**no, "Sec-Fetch-Dest": "iframe", "Sec-Fetch-Mode": "navigate"})[0], 403)
        self.assertEqual(self.req("GET", u, None, {**no, "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate"})[0], 200)
        # an HTML file of its own (sandboxed, no origin) loads its neighbours: the referrer is this server
        self.assertEqual(self.req("GET", u, None, {**no, "Referer": f"http://127.0.0.1:{self.port}/f/x.html"})[0], 200)
        self.assertEqual(self.req("GET", u, None, {"Host": f"evil.example:{self.port}"})[0], 403)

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
                                ("/open", {"path": self.deep})):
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
