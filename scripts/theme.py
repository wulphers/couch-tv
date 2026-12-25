#!/usr/bin/env python3
"""Check a theme before it is installed, and make its preview picture (docs/THEMES.md).

    .venv/bin/python scripts/theme.py check   <theme folder> [...]
    .venv/bin/python scripts/theme.py preview <theme folder> [...]    (needs Playwright, see below)
    .venv/bin/python scripts/theme.py serve   <theme folder> [...]    (then open the address it prints)

check    says what the bridge will make of the theme: whether it counts as one, what of its theme.json
         is kept and what is left out, and whether its stylesheet keeps to its own folder. It reads
         only; exit code 1 when a theme would not be listed.
preview  writes preview.jpg into the theme's folder: the home with the theme on, as the picker shows
         it. It opens the home's own preview (tv-home/web/index.html?mock=1) in a browser on this
         computer, with made up people and apps; no TV and no bridge are needed.
         Playwright: pip install -r tests/requirements.txt, then `playwright install chromium`.
serve    shows the same preview in your own browser, to try a theme by hand: the themes given are
         in the Theme button's picker (arrow keys, Enter, Escape for Back). This computer only;
         Ctrl-C stops it.

The folder's name is the theme's id (lower case letters, digits and -)."""
import argparse
import contextlib
import functools
import http.server
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))
os.environ.setdefault("COUCH_DATA", str(ROOT / "bridge" / "data"))
import themes  # noqa: E402

NOT_A_THEME_FILE = (".js", ".mjs", ".html", ".htm", ".php", ".py", ".sh", ".exe", ".apk", ".jar", ".wasm")
BIG = 3 * 1024 * 1024       # a picture or font this large is worth a second look
BIG_VIDEO = 80 * 1024 * 1024


def read(folder):
    """(theme as the TV gets it or None, [problems], [notes]) for one theme folder."""
    folder = Path(folder).resolve()
    theme_id, problems, notes = folder.name, [], []
    if not themes.ID.fullmatch(theme_id):
        return None, ["the folder's name is the theme's id: lower case letters, digits and -, at most 32 (%r is not)" % theme_id], notes
    # the folder first, as the bridge does: nothing in it is opened before it is known to hold plain
    # files and folders only (a pipe named theme.json would hold this tool up for ever)
    try:
        problem = themes.tree_problem(str(folder))
    except OSError as e:
        return None, ["the folder can not be read: %s" % e], notes
    if problem:
        return None, [problem], notes
    try:
        raw = json.loads(themes._text(str(folder), "theme.json", themes.MAX_JSON))
    except themes.Refused as e:
        return None, [str(e)], notes
    except OSError:
        return None, ["no theme.json in it"], notes
    except ValueError as e:
        return None, ["theme.json is not JSON: %s" % e], notes
    if not isinstance(raw, dict):
        return None, ["theme.json must be an object: { ... }"], notes
    theme = themes.clean(theme_id, raw, str(folder))
    if not theme:
        return None, ["no theme.css in it"], notes
    try:
        _, problem = themes._read(theme_id, str(folder))   # exactly what the bridge does
    except Exception as e:
        problem = "%s: %s" % (type(e).__name__, e)
    if problem:
        problems.append(problem)
    # what theme.json asked for and did not get
    known = {"name", "preview", "video", "look", "home", "icons", "tiles"}
    for k in sorted(set(raw) - known):
        notes.append("theme.json: %r is not something a theme has; left out" % k)
    for k in ("preview", "video", "look"):
        if k in raw and k not in theme:
            notes.append("theme.json: %s %r is left out (%s)" % (k, raw[k], {
                "preview": "no such file in the theme's folder", "video": "not an .mp4 or .webm file in the theme's folder",
                "look": "must be one of " + ", ".join(themes.LOOKS)}[k]))
    for part in ("home", "icons", "tiles"):
        asked = raw.get(part) if isinstance(raw.get(part), dict) else {}
        for k in sorted(set(asked) - set(theme.get(part, {}))):
            why = {"home": "not a setting a theme may set, or not a value it may have",
                   "icons": "no such file in the theme's folder, or not an app's package name",
                   "tiles": "no such file in the theme's folder, or not one of " + ", ".join(themes.TILES)}[part]
            notes.append("theme.json: %s.%s %r is left out (%s)" % (part, k, asked[k], why))
    if "preview" not in theme:
        notes.append("no preview picture: the picker shows the first letter of its name (scripts/theme.py preview makes one)")
    for f in sorted(folder.rglob("*")):
        if not f.is_file():
            continue
        rel, size = f.relative_to(folder).as_posix(), f.stat().st_size
        if f.suffix.lower() in NOT_A_THEME_FILE:
            notes.append("%s: nothing in a theme is run, so this file has no use in one" % rel)
        elif f.suffix.lower() in themes.VIDEO and size > BIG_VIDEO:
            notes.append("%s is %d MB: a long way to stream to a TV" % (rel, size // 2**20))
        elif f.suffix.lower() not in themes.VIDEO and size > BIG:
            notes.append("%s is %.1f MB: every TV keeps its own copy of a theme's pictures and fonts" % (rel, size / 2**20))
    return (None if problems else theme), problems, notes


def check(folders):
    bad = 0
    for folder in folders:
        theme, problems, notes = read(folder)
        print("%s: %s" % (Path(folder).name, "ok, listed as \"%s\"" % theme["name"] if theme else "NOT LISTED"))
        for line in problems:
            print("  problem: " + line)
        for line in notes:
            print("  note: " + line)
        if theme:
            kept = {k: v for k, v in theme.items() if k not in ("id", "name")}
            print("  the TV gets: " + (json.dumps(kept) if kept else "its stylesheet only"))
            print("  it goes on " + ("with a restart of the home (it has home settings or a look of its own)"
                                     if theme.get("home") or theme.get("look") else "at once (stylesheet only)"))
        bad += 0 if theme else 1
    return 1 if bad else 0


class Handler(http.server.SimpleHTTPRequestHandler):
    """The home's web files (tv-home/web/, and the app logos its preview borrows from the phone
    remote) and nothing else of the repo, with /tv-home/web/themes/<id>/ read from the theme folders given. Only a browser on this computer that asked for this computer by
    name gets an answer: a web page elsewhere can not have a browser here read files through it."""
    folders = {}
    listed = None    # serve: the list the bridge would hand over, put in front of themes.js
    WEB = ("/tv-home/web/", "/remote/src/app-logos/")

    def allowed(self):
        host = (self.headers.get("Host") or "").lower()
        port = self.server.server_address[1]
        if host not in ("127.0.0.1:%d" % port, "localhost:%d" % port):
            return False
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        return path.startswith(self.WEB) and ".." not in path and "\\" not in path and "%" not in path

    def send_head(self):
        if not self.allowed():
            self.send_error(404)
            return None
        return super().send_head()

    def list_directory(self, path):
        self.send_error(404)
        return None

    def do_GET(self):
        if not self.allowed():
            self.send_error(404)
            return
        if self.listed is not None and self.path.split("?", 1)[0] == "/tv-home/web/themes.js":
            body = ("window.COUCH_THEMES = " + json.dumps(self.listed) + ";\n").encode() + (ROOT / "tv-home" / "web" / "themes.js").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def translate_path(self, path):
        clean = path.split("?", 1)[0].split("#", 1)[0]
        prefix = "/tv-home/web/themes/"
        if clean.startswith(prefix):
            theme_id, _, rest = clean[len(prefix):].partition("/")
            folder = self.folders.get(theme_id)
            if folder and ".." not in rest:
                return os.path.join(folder, *[p for p in rest.split("/") if p])
            if theme_id != "README.md":
                return os.path.join(str(ROOT), "no-such-theme")   # only the themes given, not what else is in the folder
        return super().translate_path(path)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        if self.path.startswith("/tv-home/web/themes/"):     # as the bridge sends a theme's files
            for k, v in themes.SAFE_HEADERS.items():
                self.send_header(k, v)
        super().end_headers()

    def log_message(self, *args):
        pass


@contextlib.contextmanager
def serve(folders, port=0, listed=None):
    """A web server on this computer only, for the home's preview with these theme folders in it.
    Yields the address of tv-home/web/index.html. A folder that does not pass the check is not
    served at all: the picker would not list it, and nothing is read from a folder that may hold links."""
    names = {Path(f).resolve().name: str(Path(f).resolve()) for f in folders if read(f)[0]}
    handler = functools.partial(type("H", (Handler,), {"folders": names, "listed": listed}), directory=str(ROOT))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield "http://127.0.0.1:%d/tv-home/web/index.html" % httpd.server_address[1]
    finally:
        httpd.shutdown()
        httpd.server_close()


def listed(folders):
    """What the bridge would hand the TV for these folders: COUCH_CONFIG.themes."""
    out = []
    for f in folders:
        theme, problems, _ = read(f)
        if theme:
            out.append(theme)
    return {"list": out, "default": "", "people": {}}


def preview(folders, query="mock=1&reset=1&people=3&quick=sleep,theme&dock=5"):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright is not installed: pip install -r tests/requirements.txt, then: playwright install chromium")
        return 2
    code = 0
    with serve(folders) as base, sync_playwright() as p:
        browser = p.chromium.launch()
        for folder in folders:
            theme, problems, _ = read(folder)
            if not theme:
                print("%s: NOT LISTED, no preview made (%s)" % (Path(folder).name, "; ".join(problems)))
                code = 1
                continue
            state = dict(listed([folder]), default=theme["id"])
            # a third of full HD: the picker shows a preview about that large
            ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1 / 3)
            ctx.add_init_script("window.COUCH_THEMES = " + json.dumps(state) + ";")
            page = ctx.new_page()
            page.goto(base + "?" + query, wait_until="networkidle")
            page.wait_for_function("window.CouchThemes && CouchThemes.current() === %s && !document.documentElement.classList.contains('th-wait')"
                                   % json.dumps(theme["id"]), timeout=15000)
            page.wait_for_timeout(2500)   # pictures in, the video (if any) playing
            # written beside it and moved into place: if preview.jpg is a link to some other file,
            # the link is replaced, never the file it points at
            target = Path(folder).resolve() / "preview.jpg"
            fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".preview-", suffix=".jpg")
            try:
                os.write(fd, page.screenshot(type="jpeg", quality=82))
                os.close(fd)
                os.chmod(tmp, 0o644)
                os.replace(tmp, target)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
                raise
            ctx.close()
            named = (read(folder)[0] or {}).get("preview") == "preview.jpg"
            print("%s: wrote %s%s" % (theme["id"], target, "" if named else '  (add "preview": "preview.jpg" to its theme.json)'))
        browser.close()
    return code


def by_hand(folders, port):
    code = check(folders)
    with serve(folders, port=port, listed=listed(folders)) as base:
        print("\nOpen  %s?mock=1&people=3&quick=sleep,theme&dock=5\nUp, then Right to the Theme button; Enter is OK, Escape is Back. Ctrl-C stops this."
              % base)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
    return code


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["check", "preview", "serve"])
    ap.add_argument("folders", nargs="+", help="theme folders")
    ap.add_argument("--port", type=int, default=8765, help="serve: the port on this computer (default 8765)")
    args = ap.parse_args()
    sys.exit(check(args.folders) if args.what == "check" else preview(args.folders) if args.what == "preview"
             else by_hand(args.folders, args.port))


if __name__ == "__main__":
    main()
