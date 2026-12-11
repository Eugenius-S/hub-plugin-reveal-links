# Links to Finder — an Agents Hub plugin

Any absolute file path in session chats becomes a link, with or without backticks: `D:/…`, `D:\…`, `/Users/…`, `~/…`,
with spaces and any letters in names. Where the path ends is decided by the disk, not by guessing from the text: only a
path that exists becomes a link, and the link covers the part that exists.

- A plain click opens the file itself in a new tab, as it is (text as text, pictures, video, PDF); a folder opens in
  Finder or Explorer.
- A plain click on a `.md` file opens it in its app on this computer when the hub allows it (a hub with
  the setting "Open .md files in their app", `files.open_md_in_app`, turned on). Where the hub refuses (the
  setting is off, the file is outside the hub's folders), the click opens a tab as above. A second click while the first
  one is on its way asks nothing.
- Cmd-click (Ctrl-click on Windows) opens the folder with the file selected: Finder on Mac, Explorer on Windows.
- The hub's own file links get the same clicks.

Works on the computer where the hub runs (the page on `localhost` or `127.0.0.1`); elsewhere the plugin stays off and
the links work as the hub makes them.

## The process

The plugin runs `reveal.py` (Python stdlib only). It is a small server on `127.0.0.1`, the first free port of
48731–48738, and it:

- checks which pieces of chat text are existing paths (`POST /check`), so that nothing that is not a file becomes a link;
- serves a file as it is for a click (`GET /f/<path>`): read only, with a sandbox, to this computer only;
- opens Finder or Explorer (`POST /reveal`, `POST /open`): only for a path that exists, without a shell
  (`open -R <path>` on Mac, `explorer /select,"<path>"` on Windows).

It answers only the hub's page. On every start it makes a new key and writes it with its port into `process.json` in
the plugin folder; the hub serves that file only to its own page (same origin, the hub checks `Host`, no CORS for other
pages), and the page sends the key in the `X-Reveal-Token` header. A request without the key, from any other page on
any `localhost` port, gets 403: no path is checked, no window opens, and the refusal carries no CORS header. `Origin`
and `Host` must still be `localhost` or `127.0.0.1` (the second layer). A file tab (`GET /f/<path>`) stays as before:
a tab opened directly or a page of this computer. Without the process the plugin works as before: a click opens the
hub's "Files".

Install: Settings -> Plugins -> Available -> reveal-links. The process is a separate right: the hub asks to allow it.

Tests: `python -m unittest discover -s tests`.

UI language: English, or Russian when the hub language is Russian.

Code — MIT.

Icon — [3D Fluency](https://icons8.com/icons/3d-fluency) by Icons8.
