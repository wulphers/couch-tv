"""Themes (this fork; docs/THEMES.md): a theme for each person, and the Theme quick button.

bridge/themes.py: which theme folders count as themes, what of a theme.json reaches the TV, the check
of a theme's stylesheet (nothing from outside its own folder), who uses which theme, and the routes it
adds to the real server through bridge/private_routes.py. The table of home settings a theme may set is
kept the same here and in tv-home/web/themes.js (checked with node when it is installed)."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("COUCH_DATA", tempfile.mkdtemp(prefix="couchtv-themes-"))
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))
import config  # noqa: E402
import themes  # noqa: E402

CSS_FINE = [
    ".a { background: url(bg.jpg); }",
    ".a { background: url(\"img/bg.webp\"), url( './x.png' ); }",
    "@font-face { font-family: T; src: url(fonts/a.woff2) format(\"woff2\"); }",
    ".a { filter: url(#soft); }",
    ".a { background: url(data:image/png;base64,AAAA); }",
    "/* a plain comment */ .a { color: red; content: \"\\2014\"; }",
    ".a { background-image: linear-gradient(#000, #fff); }",
]
CSS_REFUSED = [
    "@import \"x.css\";",
    "@IMPORT url(x.css);",
    "@\\69mport \"x.css\";",                                   # an escaped letter is still @import
    ".a { background: url(http://e.example/x); }",
    ".a { background: url(//e.example/x); }",
    ".a { background: url(/etc/x); }",
    ".a { background: url(../x.png); }",
    ".a { background: u\\72l(http\\3a //e.example); }",         # escapes, as a browser reads them
    ".a { background: u\\72\r\nl(http\\3a\r\n//e.example/x.png); }",   # ... with the line end a browser reads as one
    "@\\69\r\nmport 'x.css';",
    ".a { background: u\\72\rl(http\\3a\f//e.example/x.png); }",
    ".a { background: URL( \"HTTPS://e.example\" ); }",
    ".a { background: url(http:e.example/x); }",               # no slashes: still another place from an https page
    ".a { background: image-set(\"x.png\" 1x); }",
    ".a { background: -webkit-image-set(url(x.png) 1x); }",
    "@font-face { src: src(\"x\"); }",
    "/* see https://fonts.example */ .a { color: red; }",     # a link in a comment counts too, on purpose
    ".a { content: \"//e.example\"; }",
    ".a { background: url(data:image/svg+xml,<svg xmlns=\"http://www.w3.org/2000/svg\"/>); }",
    ".a { background: url(x.png }",
    ".a { background: url(javascript:alert(1)); }",
    ".a { background: url(a\"b) ; x: url(//e.example/x); }",   # a browser and a careless reader disagree on what is quoted here
    ".a { background: url(/* ) ; b: url(//e.example/x) ; c: url( */x.png); }",
    ".a { background: url(\\\\\\\\e.example/x); }",
    "@charset \"utf-7\"; .a { color: red; }",                  # the TV's browser must read the same text we did
    "@ch\\61rset \"utf-16\";",
    ".a { color: red; }\x1b$)C",                                # ISO-2022 and friends switch encoding with ESC
    ".a { color: red; }\x00",
]
# written to be slow to check: each must still be answered at once
CSS_SLOW = {
    "a long run of letters": "a" * 900_000,
    "url( and a long run of spaces": "url(" + " " * 900_000,
    "url( many times": "url(x.png) " * 90_000,
    "a quote that never closes": "url('" + "a" * 900_000,
    "nothing but quotes": "'" * 450_000 + "\"" * 450_000,
    "nothing but escapes": "\\41 " * 200_000,
}


def make(folder, theme_id, meta=None, css=".a { color: red; }", files=()):
    d = Path(folder) / theme_id
    d.mkdir(parents=True)
    if meta is not None:
        (d / "theme.json").write_text(meta if isinstance(meta, str) else json.dumps(meta), encoding="utf-8")
    if css is not None:
        (d / "theme.css").write_text(css, encoding="utf-8")
    for f in files:
        (d / f).parent.mkdir(parents=True, exist_ok=True)
        (d / f).write_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'/>" if f.lower().endswith(".svg") else b"x")
    return d


class Stylesheet(unittest.TestCase):
    def test_a_theme_that_keeps_to_its_folder_is_fine(self):
        for css in CSS_FINE:
            self.assertEqual(themes.css_problem(css), "", css)

    def test_anything_from_outside_is_refused(self):
        for css in CSS_REFUSED:
            self.assertTrue(themes.css_problem(css), css)

    def test_a_stylesheet_written_to_be_slow_is_not(self):
        for name, css in CSS_SLOW.items():
            started = time.monotonic()
            themes.css_problem(css)
            self.assertLess(time.monotonic() - started, 5, name)


class Folders(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="couchtv-themes-web-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        p = patch.object(themes, "THEMES_DIR", self.dir)
        p.start()
        self.addCleanup(p.stop)
        themes._cache.update(sig=None, list=[])
        themes._listed.update(at=0.0)

    def ids(self):
        return [t["id"] for t in themes.installed()]

    def test_what_counts_as_a_theme(self):
        make(self.dir, "ember", {"name": "Ember"})
        make(self.dir, "no-css", {"name": "x"}, css=None)
        make(self.dir, "no-json", None)
        make(self.dir, "bad-json", "{not json")
        make(self.dir, "a-list", "[1, 2]")
        make(self.dir, "Upper", {"name": "x"})          # ids are lower case
        make(self.dir, "phones-home", {"name": "x"}, css=".a { background: url(https://e.example/x.png); }")
        with self.assertLogs("bridge", level="WARNING") as logs:
            self.assertEqual(self.ids(), ["ember"])
        self.assertTrue(any("phones-home" in line and "outside address" in line for line in logs.output))

    def test_only_the_allowed_parts_reach_the_tv(self):
        make(self.dir, "full", {
            "name": "  Full\n theme  ", "preview": "preview.jpg", "video": "loop.webm", "look": "oled",
            "home": {"scenes": ["fog", "dawn"], "dock_size": 5.0, "glass": "lite", "moving_tiles": False, "text_scale": 1.1,
                     "ambient_weather": "snow",
                     # wrong kinds, wrong values, and keys a theme has no business setting
                     "scene_seconds": "20", "dock": "sideways", "clock_seconds": 1, "glass_amount": 9, "icon_set": ["line"],
                     "video_url": "https://e.example/a.mp4", "language": "de", "hide_packages": ["com.x"], "apps": {}},
            "icons": {"com.netflix.ninja": "icons/n.svg", "com.gone.app": "icons/missing.svg", "bad pkg!": "icons/n.svg",
                      "com.up.app": "../other/x.svg"},
            "tiles": {"gear": "icons/gear.svg", "more": "icons/nope.svg", "power": "icons/gear.svg"},
            "script": "evil.js", "css": "other.css", "id": "another-id"},
            files=["preview.jpg", "loop.webm", "icons/n.svg", "icons/gear.svg", "other.css"])
        (theme,) = themes.installed()
        self.assertEqual(theme, {
            "id": "full", "name": "Full  theme", "preview": "preview.jpg", "video": "loop.webm", "look": "oled",
            "home": {"scenes": ["fog", "dawn"], "dock_size": 5, "glass": "lite", "moving_tiles": False, "text_scale": 1.1,
                     "ambient_weather": "snow"},
            "icons": {"com.netflix.ninja": "icons/n.svg"}, "tiles": {"gear": "icons/gear.svg"}})

    def test_a_file_outside_the_folder_is_never_named(self):
        make(self.dir, "names", {"name": "x", "preview": "../ember/preview.jpg", "video": "/etc/passwd.mp4",
                                 "icons": {"com.a.b": "/etc/hostname"}, "tiles": {"gear": "a/../../x.svg"}})
        (theme,) = themes.installed()
        self.assertEqual(theme, {"id": "names", "name": "x"})

    def soon(self, what=themes.installed, seconds=10):
        """what(), on a thread of its own: a read that waits for ever fails the test, it does not hang it."""
        box = {}

        def run():
            try:
                box["got"] = what()
            except BaseException as e:   # handed to the test
                box["error"] = e
        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(seconds)
        self.assertFalse(t.is_alive(), "it did not come back: something in a theme folder was opened that is not a plain file")
        if "error" in box:
            raise box["error"]
        return box["got"]

    @unittest.skipUnless(hasattr(os, "mkfifo") and hasattr(os, "symlink"), "needs pipes and links")
    def test_a_theme_holds_plain_files_and_folders_only(self):
        outside = Path(self.dir).parent / (Path(self.dir).name + "-outside.jpg")
        outside.write_bytes(b"x")
        self.addCleanup(outside.unlink)
        elsewhere = tempfile.mkdtemp(prefix="couchtv-themes-elsewhere-")
        self.addCleanup(shutil.rmtree, elsewhere, True)
        make(self.dir, "ember", {"name": "Ember"}, files=["icons/a.svg", "fonts/x/y/z.woff2", ".DS_Store"])
        # a file that is not a stylesheet, a picture, a font or a video: a page or a script of its own
        make(self.dir, "has-script", {"name": "x"}, files=["evil.js"])
        make(self.dir, "has-page", {"name": "x"}, files=["icons/a.svg", "icons/more/index.HTML"])
        # a second name for a file kept outside (a hard link): a plain file to look at, and not the theme's own
        d = make(self.dir, "hard-link", {"name": "x"})
        os.link(outside, d / "leak.txt")
        d = make(self.dir, "hard-json", None)
        os.link(make(elsewhere, "other", {"name": "x"}) / "theme.json", d / "theme.json")
        # the one kind of picture that can hold script
        for name, body in (("svg-script", "<script>1</script>"), ("svg-handler", "<g onload='x()'/>"), ("svg-link", "<a href='javascript:1'/>"),
                           ("svg-outside", "<use href='other.svg#a'/>"), ("svg-page", "<foreignObject/>"), ("svg-moving", "<set attributeName='href' to='javascript:1'/>")):
            d = make(self.dir, name, {"name": "x"})
            (d / "icons").mkdir()
            (d / "icons" / "a.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'>%s</svg>" % body)
        d = make(self.dir, "svg-entity", {"name": "x"})
        (d / "a.svg").write_text("<!DOCTYPE svg [<!ENTITY x 'y'>]><svg xmlns='http://www.w3.org/2000/svg'/>")
        for name, head in (("svg-sheet", "<?xml-stylesheet type='text/xsl' href='a.svg'?>"), ("svg-sheet-two", "<?xml version='1.0'?><?xml-stylesheet href='x.css'?>"),
                           ("svg-latin", "<?xml version='1.0' encoding='utf-7'?>"), ("svg-spaced", "\n<?xml version='1.0'?>")):
            d = make(self.dir, name, {"name": "x"})
            (d / "a.svg").write_text(head + "<svg xmlns='http://www.w3.org/2000/svg'/>")
        d = make(self.dir, "svg-not", {"name": "x"})
        (d / "a.SVG").write_text("<html xmlns='http://www.w3.org/1999/xhtml'><script>1</script></html>")
        d = make(self.dir, "svg-fine", {"name": "Fine"})
        (d / "a.svg").write_text("<?xml version='1.0' encoding='UTF-8'?>\n<svg xmlns='http://www.w3.org/2000/svg' xmlns:xlink='http://www.w3.org/1999/xlink' viewBox='0 0 4 4'>"
                                 "<defs><linearGradient id='g'><stop offset='0' stop-color='#f00'/></linearGradient><path id='p' d='M0 0h4v4z'/></defs>"
                                 "<style>.a { fill: url(#g); }</style><use xlink:href='#p' class='a'/><path d='M0 0' fill=\"url('#g')\" style='stroke:url(#g)'/></svg>")
        d = make(self.dir, "link-css", {"name": "x"}, css=".a { background: url(link.jpg); }")
        os.symlink(outside, d / "link.jpg")
        # a link nobody names, two folders down, to a file of the theme's own
        d = make(self.dir, "link-deep", {"name": "x"}, files=["icons/set/a.svg"])
        os.symlink("a.svg", d / "icons" / "set" / "b.svg")
        # a folder that is a link
        d = make(self.dir, "link-folder", {"name": "x"})
        os.symlink(elsewhere, d / "pictures")
        # theme.json itself: a link to a file beside it, a link to a device with no end, and a pipe
        d = make(self.dir, "json-link", None, files=["real.json"])
        os.symlink("real.json", d / "theme.json")
        d = make(self.dir, "json-endless", None)
        os.symlink("/dev/zero", d / "theme.json")
        d = make(self.dir, "json-pipe", None)
        os.mkfifo(d / "theme.json")
        # a pipe that is not one of the two files, and a stylesheet that is one
        d = make(self.dir, "pipe-inside", {"name": "x"})
        os.mkfifo(d / "fonts.woff2")
        d = make(self.dir, "css-pipe", {"name": "x"}, css=None)
        os.mkfifo(d / "theme.css")
        # the theme's folder itself a link to a theme kept somewhere else
        os.symlink(make(elsewhere, "real", {"name": "x"}), Path(self.dir) / "whole-link")
        with self.assertLogs("bridge", level="WARNING") as logs:
            self.assertEqual([t["id"] for t in self.soon()], ["ember", "svg-fine"])
        why = {line.split("themes: ")[1].split(" is left out: ")[0]: line.split(" is left out: ")[1] for line in logs.output}
        self.assertEqual(sorted(why), ["css-pipe", "hard-json", "hard-link", "has-page", "has-script", "json-endless", "json-link", "json-pipe",
                                       "link-css", "link-deep", "link-folder", "pipe-inside", "svg-entity", "svg-handler", "svg-latin", "svg-link",
                                       "svg-moving", "svg-not", "svg-outside", "svg-page", "svg-script", "svg-sheet", "svg-sheet-two", "svg-spaced",
                                       "whole-link"])
        for name in ("hard-link", "hard-json"):
            self.assertIn("hard link", why[name])
        for name in ("has-page", "has-script"):
            self.assertIn("stylesheets, pictures, fonts and video", why[name])
        for name in ("link-css", "link-deep", "link-folder", "json-link", "json-endless"):
            self.assertIn("is a link", why[name], name)
        self.assertIn("icons/set/b.svg", why["link-deep"])
        for name in ("json-pipe", "pipe-inside", "css-pipe"):
            self.assertIn("is not a plain file", why[name], name)
        self.assertEqual(why["whole-link"], "it is a link, not a folder")
        # the tool that checks a theme before it is installed says the same, and comes back as well
        sys.path.insert(0, str(ROOT / "scripts"))
        import theme as tool
        for name in ("json-pipe", "json-endless", "link-css", "pipe-inside"):
            theme, problems, _ = self.soon(lambda: tool.read(str(Path(self.dir) / name)))
            self.assertIsNone(theme, name)
            self.assertIn("plain files and folders only", problems[0], name)

    @unittest.skipUnless(hasattr(os, "symlink"), "needs links")
    def test_a_link_put_in_later_takes_the_theme_off_the_list(self):
        d = make(self.dir, "ember", {"name": "Ember"}, files=["icons/a.svg"])
        self.assertEqual(self.ids(), ["ember"])
        os.symlink("a.svg", d / "icons" / "b.svg")   # neither theme.json nor theme.css changes
        with self.assertLogs("bridge", level="WARNING"):
            self.assertEqual(self.ids(), [])
        os.unlink(d / "icons" / "b.svg")
        self.assertEqual(self.ids(), ["ember"])

    def test_a_theme_is_a_small_folder(self):
        make(self.dir, "deep", {"name": "x"}, files=["a/b/c/d/too-deep.png"])
        make(self.dir, "fine", {"name": "x"}, files=["a/b/c/as-deep-as-it-goes.png"])
        with patch.object(themes, "MAX_FILES", 12):
            make(self.dir, "many", {"name": "x"}, files=["p%d.png" % i for i in range(11)])   # 13 with its two files
            make(self.dir, "some", {"name": "x"}, files=["p%d.png" % i for i in range(10)])   # 12
            with self.assertLogs("bridge", level="WARNING") as logs:
                self.assertEqual(self.ids(), ["fine", "some"])
        self.assertTrue(any("deep" in line and "3 deep at most" in line for line in logs.output), logs.output)
        self.assertTrue(any("many" in line and "more than 12 files" in line for line in logs.output), logs.output)

    @unittest.skipUnless(hasattr(os, "mkfifo") and hasattr(os, "symlink"), "needs pipes and links")
    def test_the_two_files_are_read_with_care(self):
        """_text() on its own, without the look over the folder first."""
        d = make(self.dir, "t", {"name": "x"}, css="x" * 100, files=["a-folder/x"])
        self.assertEqual(themes._text(str(d), "theme.css", 100), "x" * 100)      # as long as it may be
        with self.assertRaisesRegex(themes.Refused, "too big"):
            themes._text(str(d), "theme.css", 99)
        os.symlink("theme.css", d / "link.css")
        os.symlink("/dev/zero", d / "endless.css")
        os.mkfifo(d / "pipe.css")
        for name, why in (("link.css", "is a link"), ("endless.css", "is a link"), ("pipe.css", "not a plain file"), ("a-folder", "not a plain file")):
            with self.assertRaisesRegex(themes.Refused, why):
                self.soon(lambda: themes._text(str(d), name, 100))
        with self.assertRaises(FileNotFoundError):
            themes._text(str(d), "missing.css", 100)
        # a file that grows after its size was asked is still not read past the limit
        real_fstat = os.fstat

        class Small:
            def __init__(self, st):
                self.st_mode, self.st_size, self.st_nlink = st.st_mode, 1, 1
        with patch.object(themes.os, "fstat", lambda fd: Small(real_fstat(fd))), self.assertRaisesRegex(themes.Refused, "too big"):
            themes._text(str(d), "theme.css", 50)

    def test_a_changed_theme_is_read_again(self):
        d = make(self.dir, "ember", {"name": "Ember"})
        self.assertEqual(themes.installed()[0]["name"], "Ember")
        (d / "theme.json").write_text(json.dumps({"name": "Ember two"}), encoding="utf-8")
        self.assertEqual(themes.installed()[0]["name"], "Ember two")
        (d / "theme.css").write_text("@import 'x.css';  /* longer than before */", encoding="utf-8")
        with self.assertLogs("bridge", level="WARNING"):
            self.assertEqual(self.ids(), [])

    def test_one_bad_theme_never_stops_the_others(self):
        make(self.dir, "ember", {"name": "Ember"})
        make(self.dir, "deep", "[" * 100_000 + "]" * 100_000)          # nested too deep to read
        make(self.dir, "latin", {"name": "x"}, css=None)
        (Path(self.dir) / "latin" / "theme.css").write_bytes(b".a { content: \"caf\xe9\"; }")   # not UTF-8
        make(self.dir, "wide", {"name": "x"}, css=None)
        (Path(self.dir) / "wide" / "theme.css").write_bytes(".a { color: red; }".encode("utf-16"))
        make(self.dir, "huge", {"name": "x"}, css="/* " + "x" * themes.MAX_CSS + " */")
        with self.assertLogs("bridge", level="WARNING") as logs:
            self.assertEqual(self.ids(), ["ember"])
        self.assertEqual(len(logs.output), 4, logs.output)

    def test_no_themes_folder_is_no_themes(self):
        with patch.object(themes, "THEMES_DIR", os.path.join(self.dir, "missing")):
            self.assertEqual(themes.installed(), [])


class WhoUsesWhich(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="couchtv-themes-web-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.data = tempfile.mkdtemp(prefix="couchtv-themes-data-")
        self.addCleanup(shutil.rmtree, self.data, True)
        for p in (patch.object(themes, "THEMES_DIR", self.dir),
                  patch.object(themes, "PICKS", os.path.join(self.data, "themes.json")),
                  patch.object(config, "PEOPLE_IDS", ["sam", "alex"]),
                  patch.dict(config.CONFIG, {"themes": {"default": "ember", "people": {"sam": "mono", "nobody": "ember", "alex": "gone"}}})):
            p.start()
            self.addCleanup(p.stop)
        themes._cache.update(sig=None, list=[])
        themes._listed.update(at=0.0)
        make(self.dir, "ember", {"name": "Ember"})
        make(self.dir, "mono", {"name": "Mono"})

    def test_config_gives_the_start_and_a_choice_on_the_tv_wins(self):
        st = themes.state()
        self.assertEqual([t["id"] for t in st["list"]], ["ember", "mono"])
        self.assertEqual((st["default"], st["people"]), ("ember", {"sam": "mono"}))
        themes.pick("sam", "ember")
        themes.pick("alex", "")                      # "" is a choice: no theme, whatever the default
        themes.pick("*", "mono")                     # a home with no people
        self.assertEqual(themes.state()["people"], {"sam": "ember", "alex": "", "*": "mono"})
        with open(themes.PICKS, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"people": {"sam": "ember", "alex": "", "*": "mono"}})

    def test_a_choice_must_be_a_person_and_an_installed_theme(self):
        for person, theme in (("nobody", "ember"), ("sam", "gone"), ("sam", "../ember"), (None, "ember"), ("sam", None), ("sam", 5)):
            with self.assertRaises(ValueError):
                themes.pick(person, theme)
        self.assertFalse(os.path.exists(themes.PICKS))

    def test_a_removed_theme_or_person_drops_out(self):
        themes.pick("sam", "ember")
        themes.pick("alex", "mono")
        shutil.rmtree(os.path.join(self.dir, "mono"))
        with patch.object(config, "PEOPLE_IDS", ["alex"]):
            self.assertEqual(themes.state()["people"], {})
        self.assertEqual(themes.state()["people"], {"sam": "ember"})


class InTheRealServer(unittest.IsolatedAsyncioTestCase):
    """bridge/private_routes.py puts themes into the unchanged server.py."""

    async def asyncSetUp(self):
        from aiohttp.test_utils import TestClient, TestServer
        import server
        self.server = server
        self.dir = tempfile.mkdtemp(prefix="couchtv-themes-web-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.data = tempfile.mkdtemp(prefix="couchtv-themes-data-")
        self.addCleanup(shutil.rmtree, self.data, True)
        for p in (patch.object(themes, "THEMES_DIR", self.dir),
                  patch.object(themes, "PICKS", os.path.join(self.data, "themes.json")),
                  patch.object(config, "PEOPLE_IDS", ["sam", "alex"]),
                  patch.dict(config.CONFIG, {"themes": {}})):
            p.start()
            self.addCleanup(p.stop)
        themes._cache.update(sig=None, list=[])
        themes._listed.update(at=0.0)
        make(self.dir, "ember", {"name": "Ember", "video": "loop.mp4"}, files=["loop.mp4"])
        self.client = TestClient(TestServer(server.make_app()))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_routes_config_and_quick_button(self):
        self.assertIn("theme", config.QUICK_IDS)
        r = await self.client.get("/api/themes")
        self.assertEqual(r.status, 200, await r.text())
        self.assertEqual([t["id"] for t in (await r.json())["themes"]["list"]], ["ember"])
        r = await self.client.post("/api/themes", json={"person": "sam", "theme": "ember"})
        self.assertEqual(r.status, 200, await r.text())
        self.assertEqual((await r.json())["themes"]["people"], {"sam": "ember"})
        r = await self.client.post("/api/themes", json={"person": "sam", "theme": "nope"})
        self.assertEqual(r.status, 400)
        r = await self.client.post("/api/themes", json={"person": "stranger", "theme": "ember"})
        self.assertEqual(r.status, 400)
        # the TV home reads it from config.js, so its saved copy has it with this computer off
        text = await (await self.client.get("/tv/config.js")).text()
        cfg = json.loads(text[text.index("{"):text.rindex("}") + 1])
        self.assertEqual(cfg["themes"]["people"], {"sam": "ember"})
        self.assertEqual(cfg["themes"]["list"][0]["video"], "loop.mp4")

    async def test_config_js_is_served_whatever_is_wrong_with_themes(self):
        with patch.object(themes, "state", side_effect=RuntimeError("broken")), self.assertLogs("bridge", level="ERROR"):
            r = await self.client.get("/tv/config.js")
            text = await r.text()
        self.assertEqual(r.status, 200)
        cfg = json.loads(text[text.index("{"):text.rindex("}") + 1])
        self.assertEqual(cfg["themes"], {"list": [], "default": "", "people": {}})
        self.assertIn("people", cfg)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs pipes")
    async def test_a_pipe_in_a_theme_folder_does_not_hold_the_bridge_up(self):
        os.mkfifo(make(self.dir, "pipe", None) / "theme.json")
        with self.assertLogs("bridge", level="WARNING"):
            r = await asyncio.wait_for(self.client.get("/tv/config.js"), 10)
            text = await r.text()
        cfg = json.loads(text[text.index("{"):text.rindex("}") + 1])
        self.assertEqual([t["id"] for t in cfg["themes"]["list"]], ["ember"])
        # and a bridge that starts with one there starts
        themes._cache.update(sig=None, list=[])
        themes._listed.update(at=0.0)
        with self.assertLogs("bridge", level="WARNING"):
            self.assertIsNotNone(await asyncio.wait_for(asyncio.to_thread(self.server.make_app), 10))

    @unittest.skipUnless(hasattr(os, "symlink"), "needs links")
    async def test_a_theme_that_is_left_out_is_left_out_whole(self):
        """Not in the picker's list, not in the TV's saved copy, not served."""
        web_dir = tempfile.mkdtemp(prefix="couchtv-themes-home-")
        self.addCleanup(shutil.rmtree, web_dir, True)
        os.makedirs(os.path.join(web_dir, "backgrounds"))
        Path(web_dir, "index.html").write_text("<html></html>")
        Path(web_dir, "backgrounds", "family.jpg").write_bytes(b"PHOTO")
        tdir = os.path.join(web_dir, "themes")
        make(tdir, "ember", {"name": "Ember"}, files=["bg.jpg"])
        Path(tdir, "README.md").write_text("themes go here")
        linked = make(tdir, "linked", {"name": "x"}, files=["bg.jpg"])
        os.symlink("../../backgrounds/family.jpg", linked / "link.png")
        os.symlink("nowhere.png", linked / "broken.png")          # a link to nothing stopped the whole list
        make(tdir, "Not An Id", {"name": "x"})
        # a folder's own address: static_handler answers it with the index.html in it, wherever that points
        secret = Path(web_dir).parent / (Path(web_dir).name + "-outside.txt")
        secret.write_text("OUTSIDE")
        self.addCleanup(secret.unlink)
        os.symlink(secret, linked / "index.html")
        os.makedirs(os.path.join(web_dir, "extras"))
        os.symlink(secret, os.path.join(web_dir, "extras", "index.html"))      # not a theme at all: the same hole
        os.symlink(secret, os.path.join(tdir, "loose-link.txt"))
        with open(os.fsencode(tdir) + b"/\xff.txt", "wb") as f:                # a name the manifest can not write
            f.write(b"x")
        odd = make(tdir, "odd-name", {"name": "x"})
        with open(os.fsencode(str(odd)) + b"/\xff.png", "wb") as f:
            f.write(b"x")
        make(tdir, "odd-name-two", {"name": "x"}, files=["a\nb.png"])
        page = make(tdir, "with-a-page", {"name": "x"})                # a page of its own would run script from this address
        (page / "payload.html").write_text("<script>fetch('/tv/config.js')</script>")
        make(tdir, "no-ending", {"name": "x"}, files=["payload"])
        (Path(tdir) / "ember" / "mark.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'><path d='M0 0h4v4z'/></svg>")
        scripted = make(tdir, "scripted-svg", {"name": "x"})          # the TV's saved copy sends no headers: no script gets that far
        (scripted / "mark.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'><script>fetch('/tv/config.js')</script></svg>")
        hard = make(tdir, "hard-link", {"name": "x"})                  # the same file as one outside the theme, by a second name
        os.link(secret, hard / "leak.txt")
        os.link(secret, os.path.join(tdir, "loose-leak.txt"))
        Path(tdir, "loose.html").write_text("<script>1</script>")
        deep = make(tdir, "deep", {"name": "x"})                       # left out at four folders; the list must not walk it
        here = os.getcwd()
        os.chdir(deep)
        try:
            for _ in range(1100):
                os.mkdir("a")
                os.chdir("a")
        finally:
            os.chdir(here)
        self.addCleanup(os.system, "rm -rf '%s'" % deep)
        os.symlink("nowhere", os.path.join(web_dir, "backgrounds", "gone.jpg"))   # not a theme's: the list goes on
        from aiohttp.test_utils import TestClient, TestServer
        with patch.object(themes, "THEMES_DIR", tdir), patch.object(self.server, "LAUNCHER_DIR", web_dir):
            themes._cache.update(sig=None, list=[])
            themes._listed.update(at=0.0)
            client = TestClient(TestServer(self.server.make_app()))
            await client.start_server()
            try:
                self.assertEqual([t["id"] for t in themes.installed()], ["ember"])
                r = await client.get("/tv/manifest.json")
                self.assertEqual(r.status, 200, await r.text())
                listed = sorted(f["path"] for f in (await r.json())["files"] if f["path"].startswith("themes/"))
                self.assertEqual(listed, ["themes/README.md", "themes/ember/bg.jpg", "themes/ember/mark.svg", "themes/ember/theme.css", "themes/ember/theme.json"])
                for path in ("/tv/themes/ember/mark.svg", "/tv/themes/ember/theme.css", "/tv/themes/README.md", "/tv/themes/./ember/mark.svg"):
                    r = await client.get(path)
                    self.assertEqual(r.status, 200, path)
                    self.assertTrue(r.headers.get("Content-Security-Policy", "").startswith("sandbox;"), path)
                    self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff", path)
                self.assertNotIn("Content-Security-Policy", (await client.get("/tv/index.html")).headers)
                for path in ("/tv/themes/with-a-page/payload.html", "/tv/themes/with-a-page/theme.css", "/tv/themes/no-ending/payload", "/tv/themes/loose.html",
                             "/tv/themes/scripted-svg/mark.svg", "/tv/themes/hard-link/leak.txt", "/tv/themes/hard-link/theme.css", "/tv/themes/loose-leak.txt"):
                    self.assertEqual((await client.get(path)).status, 404, path)
                inside = web_dir.rstrip("/")      # a rest that is a whole path: the handler joins it as one
                for path in ("/tv/" + inside + "/themes/linked/", "/tv/" + inside + "/themes/linked", "/tv/" + inside + "/themes/linked/link.png",
                             "/tv/" + inside + "/extras/", "/tv//" + inside + "/themes/linked/", "/tv/" + os.path.realpath(inside) + "/themes/linked/"):
                    r = await client.get(path)
                    body = await r.read()
                    self.assertIn(r.status, (403, 404), path)
                    self.assertNotIn(b"OUTSIDE", body, path)
                    self.assertNotEqual(body, b"PHOTO", path)
                for path, status in (("/tv/themes/ember/bg.jpg", 200), ("/tv/themes/README.md", 200), ("/tv/backgrounds/family.jpg", 200),
                                     ("/tv/themes/linked/link.png", 404), ("/tv/themes/linked/theme.css", 404), ("/tv/themes/linked/bg.jpg", 404),
                                     ("/tv/themes/Not%20An%20Id/theme.css", 404), ("/tv/themes/ember/../linked/link.png", 404),
                                     ("/tv//themes/linked/link.png", 404), ("/tv/./themes/linked/link.png", 404),
                                     ("/tv/themes/%6cinked/link.png", 404), ("/tv/themes//linked/link.png", 404),
                                     ("/tv/themes/linked/", 404), ("/tv/themes/linked", 404), ("/tv/themes/linked/index.html", 404),
                                     ("/tv/themes/./linked/", 404), ("/tv/themes/ember/../linked", 404), ("/tv/themes/Not%20An%20Id/", 404),
                                     ("/tv/extras/", 404), ("/tv/extras", 404), ("/tv/themes/loose-link.txt", 404),
                                     ("/tv/themes/odd-name/theme.css", 404), ("/tv/themes/ember/", 404), ("/tv/", 200),
                                     ("/tv/themes/", 200)):     # the home's own page, as for any address that is no file
                    r = await client.get(path)
                    self.assertIn(r.status, (status, 403) if status == 404 else (status,), path)
                    body = await r.read()
                    self.assertNotEqual(body, b"PHOTO" if "linked" in path else b"", path)
                    self.assertNotIn(b"OUTSIDE", body, path)
            finally:
                await client.close()

    async def test_a_themes_video_is_not_copied_to_the_tv(self):
        self.assertTrue(self.server.offline_skips("themes/ember/loop.mp4"))
        self.assertTrue(self.server.offline_skips("themes/ember/clips/a.webm"))
        self.assertFalse(self.server.offline_skips("themes/ember/theme.css"))
        self.assertFalse(self.server.offline_skips("themes/ember/preview.jpg"))
        self.assertFalse(self.server.offline_skips("app.js"))


class TheTool(unittest.TestCase):
    """scripts/theme.py: its preview server, and what its check says."""

    def setUp(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import theme as tool
        self.tool = tool
        self.dir = tempfile.mkdtemp(prefix="couchtv-themes-tool-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def get(self, base, path, host=None):
        req = urllib.request.Request(base.split("/tv-home/")[0] + path, headers={"Host": host} if host else {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b""

    def test_the_preview_server_hands_out_the_home_and_nothing_else(self):
        folder = make(self.dir, "ember", {"name": "Ember"})
        with self.tool.serve([str(folder)], listed={"list": [], "default": "", "people": {}}) as base:
            self.assertEqual(self.get(base, "/tv-home/web/index.html")[0], 200)
            self.assertEqual(self.get(base, "/remote/src/app-logos/com.netflix.ninja.png")[0], 200)   # the preview's app logos
            self.assertEqual(self.get(base, "/tv-home/web/themes/ember/theme.css"), (200, b".a { color: red; }"))
            status, body = self.get(base, "/tv-home/web/themes.js")
            self.assertEqual(status, 200)
            self.assertTrue(body.startswith(b"window.COUCH_THEMES = "))
            # the rest of the repo, a folder listing, a way out of the folder: no
            for path in ("/", "/config.example.json", "/bridge/server.py", "/.git/config", "/tv-home/", "/tv-home/web/icons/", "/remote/", "/remote/src/App.jsx",
                         "/tv-home/web/../../bridge/server.py", "/tv-home/web/%2e%2e/%2e%2e/bridge/server.py",
                         "/tv-home/web/themes/ember/../../../../bridge/server.py", "/tv-home/web/themes/other/theme.css"):
                self.assertEqual(self.get(base, path)[0], 404, path)
            # a page on another site that points its own name at this computer gets nothing
            self.assertEqual(self.get(base, "/tv-home/web/index.html", host="evil.example")[0], 404)
            self.assertEqual(self.get(base, "/tv-home/web/themes.js", host="evil.example:8765")[0], 404)

    @unittest.skipUnless(hasattr(os, "symlink"), "needs links")
    def test_a_folder_that_does_not_pass_is_not_served(self):
        secret = Path(self.dir) / "not-a-theme-file.txt"
        secret.write_text("kept elsewhere on this computer")
        good = make(self.dir, "ember", {"name": "Ember"})
        linked = make(self.dir, "linked", {"name": "x"})
        os.symlink(secret, linked / "notes.txt")
        with self.tool.serve([str(good), str(linked)], listed={"list": [], "default": "", "people": {}}) as base:
            self.assertEqual(self.get(base, "/tv-home/web/themes/ember/theme.css")[0], 200)
            self.assertEqual(self.get(base, "/tv-home/web/themes/linked/theme.css")[0], 404)
            self.assertEqual(self.get(base, "/tv-home/web/themes/linked/notes.txt")[0], 404)

    def test_check_says_what_is_wrong(self):
        good = make(self.dir, "ember", {"name": "Ember", "home": {"dock_size": 4, "language": "de"}, "colour": "red"})
        bad = make(self.dir, "leaky", {"name": "Leaky"}, css="@import url(https://fonts.example/a.css);")
        theme, problems, notes = self.tool.read(str(good))
        self.assertEqual((theme["home"], problems), ({"dock_size": 4}, []))
        self.assertTrue(any("home.language" in n for n in notes) and any("'colour'" in n for n in notes), notes)
        theme, problems, _ = self.tool.read(str(bad))
        self.assertIsNone(theme)
        self.assertIn("@import", problems[0])
        self.assertIsNone(self.tool.read(str(make(self.dir, "Bad Name", {"name": "x"})))[0])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class SameOnTheTV(unittest.TestCase):
    """tv-home/web/themes.js checks a theme again on the TV: the two must agree."""
    SCRIPT = """
      const noop = () => {};
      const el = () => ({ style: { setProperty: noop }, setAttribute: noop, appendChild: noop, insertBefore: noop, addEventListener: noop });
      global.window = { addEventListener: noop };
      global.document = { addEventListener: noop, getElementById: () => null, createElement: el,
        head: { insertBefore: noop, appendChild: noop, firstChild: null },
        documentElement: { classList: { add: noop, remove: noop, toggle: noop, length: 0 } } };
      require(process.argv[1]);
      const themes = JSON.parse(process.argv[2]);
      console.log(JSON.stringify({ rules: window.CouchThemes.rules, cleaned: themes.map(window.CouchThemes.clean) }));
    """

    def node(self, sample):
        out = subprocess.run(["node", "-e", self.SCRIPT, str(ROOT / "tv-home" / "web" / "themes.js"), json.dumps(sample)],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_the_same_home_settings_and_the_same_answers(self):
        homes = [
            {"scenes": ["fog"], "dock_size": 3, "moving_tiles": False, "glass": "on", "text_scale": 1.25, "ambient_weather": True},
            {"scenes": [], "dock_size": 0, "moving_tiles": "no", "glass": "heavy", "text_scale": 2, "ambient_weather": 1},
            {"scenes": "fog", "dock_size": "3", "scene_seconds": 4, "clock": "24h", "nav_sound": "loud", "video_url": "https://e.example"},
            {"scenes": ["Fog!"], "glass_amount": 2.5, "clock_seconds": True, "icon_set": "mac", "dock": "mac", "language": "de"},
        ]
        got = self.node([{"id": "t" + str(i), "home": h} for i, h in enumerate(homes)])
        self.assertEqual(got["rules"], json.loads(json.dumps(themes.HOME_RULES)))
        for h, cleaned in zip(homes, got["cleaned"]):
            ours = {k: v for k, v in ((k, themes._home_value(rule, h.get(k))) for k, rule in themes.HOME_RULES.items()) if v is not None}
            self.assertEqual(cleaned["home"], ours, h)

    def test_the_tv_refuses_what_the_bridge_would(self):
        bad = [{"id": "../x"}, {"id": "Upper"}, {"name": "no id"}, None, "ember"]
        self.assertEqual(self.node(bad)["cleaned"], [None] * len(bad))
        (th,) = self.node([{"id": "ok", "name": "N", "preview": "../p.jpg", "video": "a.exe", "look": "loop", "css": "other.css",
                            "icons": {"com.a": "/abs.svg", "com.b": "i/b.svg"}, "tiles": {"gear": "g.svg", "power": "p.svg"}}])["cleaned"]
        self.assertEqual((th["preview"], th["video"], th["look"], th["css"], th["icons"], th["tiles"]),
                         ("", "", "", "theme.css", {"com.b": "i/b.svg"}, {"gear": "g.svg"}))


if __name__ == "__main__":
    unittest.main()
