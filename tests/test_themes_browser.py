"""Themes on the TV home, in a real browser (this fork; docs/THEMES.md).

The home's own preview (tv-home/web/index.html?mock=1) with the three example themes, driven with
the keys a remote sends: the Theme quick button and its picker, a theme for each person, the restart
a theme with home settings needs, a theme's own icons and video, and the ways a theme can not lock
anyone out. Skipped when Playwright or its Chromium is not installed:

    pip install -r tests/requirements.txt && playwright install chromium
    python tests/test_themes_browser.py
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import theme as tool  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

EXAMPLES = [str(ROOT / "examples" / "themes" / n) for n in ("example-ember", "example-loop", "example-mono")]
HOME = "?mock=1&people=4&quick=sleep,theme&dock=4"
STATE = """() => { const r = document.documentElement, pick = document.getElementById('theme-pick');
  const root = pick && (pick.shadowRoot || pick), on = root && root.querySelector('.thp-card.thp-focus');
  return { classes: [...r.classList].filter(c => /^th-|^themed$/.test(c)).sort(), theme: CouchThemes.current(), open: CouchThemes.isOpen(),
    who: localStorage.getItem('tvhome.who'), scene: (r.className.match(/scene-\\w+/) || [''])[0],
    focus: [...document.querySelectorAll('.focus')].map(e => e.id || e.className.split(' ')[1] || e.className)[0] || '',
    card: on ? on.getAttribute('data-id') : null, cards: root ? [...root.querySelectorAll('.thp-card')].map(c => c.getAttribute('data-id')) : [],
    title: root && root.querySelector('.thp-title') ? root.querySelector('.thp-title').textContent : '',
    apps: [...document.querySelectorAll('#grid .tile.app')].map(e => e.getAttribute('data-pkg')) }; }"""


@unittest.skipUnless(sync_playwright, "Playwright is not installed")
class ThemesOnTheHome(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        try:
            cls.browser = cls.pw.chromium.launch()
        except Exception as e:   # the library without its browser
            cls.pw.stop()
            raise unittest.SkipTest("Playwright's Chromium is not installed: %s" % str(e).splitlines()[0])
        cls.server = tool.serve(EXAMPLES)
        cls.base = cls.server.__enter__()
        cls.themes = tool.listed(EXAMPLES)

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        self.assertEqual([t["id"] for t in self.themes["list"]], ["example-ember", "example-loop", "example-mono"])
        self.ctx = self.browser.new_context(viewport={"width": 1920, "height": 1080})
        self.addCleanup(self.ctx.close)
        self.ctx.add_init_script("window.COUCH_THEMES = " + json.dumps(self.themes) + ";")
        self.page = self.ctx.new_page()
        self.errors, self.loads = [], []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("load", lambda _: self.loads.append(1))
        self.page.goto(self.base + HOME + "&reset=1", wait_until="networkidle")
        self.settle()

    def settle(self):
        self.page.wait_for_load_state("networkidle")
        self.page.wait_for_function("window.CouchThemes && CouchThemes.current() !== null && !document.documentElement.classList.contains('th-wait')")
        self.page.wait_for_timeout(700)

    def state(self):
        return self.page.evaluate(STATE)

    def press(self, key, wait=300, hold=60):
        self.page.keyboard.down(key)
        self.page.wait_for_timeout(hold)
        self.page.keyboard.up(key)
        self.page.wait_for_timeout(wait)

    def to_theme_button(self):
        for _ in range(8):
            f = self.state()["focus"]
            if f == "q-theme":
                return
            self.press("ArrowRight" if f in ("people", "q-sleep") else "ArrowUp")
        self.fail("the Theme button was not reached; focus is on %r" % self.state()["focus"])

    def pick(self, theme_id):
        """Open the picker from the Theme button and choose one card."""
        self.to_theme_button()
        self.press("Enter", 400)
        st = self.state()
        self.assertTrue(st["open"])
        self.assertEqual(st["cards"], ["", "example-ember", "example-loop", "example-mono"])
        for _ in range(6):
            at = self.state()["card"]
            if at == theme_id:
                break
            self.press("ArrowRight" if st["cards"].index(at) < st["cards"].index(theme_id) else "ArrowLeft", 150)
        self.assertEqual(self.state()["card"], theme_id)
        self.press("Enter", 600)

    def next_person(self):
        self.to_theme_button()
        self.press("ArrowLeft")
        self.press("ArrowLeft")
        self.assertEqual(self.state()["focus"], "people")
        self.press("Enter", 400)
        self.press("ArrowDown")
        self.press("Enter", 600)

    def test_a_theme_for_each_person(self):
        st = self.state()
        self.assertEqual((st["classes"], st["theme"]), ([], ""))
        self.assertEqual(self.page.evaluate("document.querySelector('#q-theme span').textContent"), "Theme")

        # the first person takes Ember: a stylesheet only, so it goes on at once
        loads = len(self.loads)
        self.pick("example-ember")
        st = self.state()
        self.assertEqual((st["classes"], st["theme"], st["open"]), (["th-example-ember", "themed"], "example-ember", False))
        self.assertEqual(len(self.loads), loads, "Ember must not restart the home")
        self.assertEqual(st["focus"], "q-theme")
        self.assertEqual(self.page.evaluate("document.querySelector('#q-theme span').textContent"), "Ember")
        # its own icons: an app's logo, and the home's own Settings and More apps tiles
        icon = self.page.evaluate("""() => getComputedStyle(document.querySelector('#grid .tile[data-pkg="com.google.android.youtube.tv"] .face > img')).content""")
        self.assertIn("themes/example-ember/icons/play.png", icon)
        more = self.page.evaluate("""() => getComputedStyle(document.querySelector('#grid .tile[data-pkg="more"] .face')).backgroundImage""")
        self.assertIn("themes/example-ember/icons/more.png", more)
        first = self.state()["who"] or "the first person"

        # OK again opens the picker on the theme that is on; Back closes it and the home has the remote again
        self.press("Enter", 400)
        st = self.state()
        self.assertEqual((st["open"], st["card"]), (True, "example-ember"))
        self.assertIn("Theme for ", st["title"])
        self.press("ArrowDown", 150)      # one row of four: down stays put
        self.assertEqual(self.state()["card"], "example-ember")
        self.press("Escape", 400)
        st = self.state()
        self.assertEqual((st["open"], st["focus"], st["theme"]), (False, "q-theme", "example-ember"))

        # the next person has no theme yet: the home is plain again, at once
        self.next_person()
        st = self.state()
        self.assertNotEqual(st["who"], first)
        self.assertEqual((st["classes"], st["theme"]), ([], ""))
        second = st["who"]

        # they take Mono, which has home settings of its own: the home starts again with them
        loads = len(self.loads)
        self.pick("example-mono")
        self.settle()
        st = self.state()
        self.assertEqual(len(self.loads), loads + 1, "Mono needs one restart")
        self.assertEqual((st["classes"], st["theme"], st["who"]), (["th-example-mono", "themed"], "example-mono", second))
        self.assertEqual(st["scene"], "scene-fog")
        self.assertEqual(len([a for a in st["apps"] if a not in ("com.android.tv.settings", "more")]), 3)

        # and back to the first person: Ember again
        self.to_theme_button()
        self.press("ArrowLeft")
        self.press("ArrowLeft")
        self.press("Enter", 400)
        self.press("ArrowUp")
        self.press("Enter", 600)
        self.settle()
        st = self.state()
        self.assertEqual((st["classes"], st["theme"]), (["th-example-ember", "themed"], "example-ember"))
        self.assertNotEqual(st["who"], second)
        self.assertEqual(self.errors, [])

    def test_no_theme_is_a_choice_too(self):
        themes = dict(self.themes, default="example-ember")
        self.ctx.add_init_script("window.COUCH_THEMES = " + json.dumps(themes) + ";")
        self.page.goto(self.base + HOME + "&reset=1", wait_until="networkidle")
        self.settle()
        self.assertEqual(self.state()["theme"], "example-ember")       # the house default
        self.pick("")
        st = self.state()
        self.assertEqual((st["classes"], st["theme"]), ([], ""))
        self.page.reload(wait_until="networkidle")
        self.settle()
        self.assertEqual(self.state()["theme"], "", "the choice of no theme is kept over the default")

    def test_a_video_plays_behind_the_home(self):
        self.pick("example-loop")
        self.page.wait_for_function("document.documentElement.classList.contains('th-video-on')", timeout=10000)
        v = self.page.evaluate("""() => { const v = document.getElementById('couch-theme-video'), s = getComputedStyle(v);
          return { src: v.getAttribute('src'), muted: v.muted, loop: v.loop, paused: v.paused, w: v.getBoundingClientRect().width,
            after: v.previousElementSibling && v.previousElementSibling.id, photo: getComputedStyle(document.querySelector('.scene.on .sbg')).visibility }; }""")
        self.assertEqual(v, {"src": "themes/example-loop/loop.webm", "muted": True, "loop": True, "paused": False, "w": 1920,
                             "after": "bg", "photo": "hidden"})
        self.pick("")
        self.assertIsNone(self.page.evaluate("document.getElementById('couch-theme-video')"))
        self.assertFalse(self.page.evaluate("document.documentElement.classList.contains('th-video-on')"))
        self.assertEqual(self.errors, [])

    def test_a_theme_can_not_hide_the_picker_or_lock_anyone_out(self):
        self.pick("example-ember")
        # a stylesheet that hides everything it can reach, the Theme button and the picker included
        self.page.add_style_tag(content="#theme-pick, #theme-pick *, .thp, .thp-card, #q-theme, .quick { display: none !important; opacity: 0 !important; }")
        self.assertEqual(self.page.evaluate("getComputedStyle(document.getElementById('q-theme')).display"), "none")
        # Back held for three seconds opens the picker from anywhere on the home
        self.press("Escape", 400, hold=3200)
        self.assertTrue(self.state()["open"])
        shown = self.page.evaluate("""() => { const h = document.getElementById('theme-pick'), c = h.shadowRoot.querySelector('.thp-card'), r = c.getBoundingClientRect();
          return [getComputedStyle(h).display, getComputedStyle(h).opacity, getComputedStyle(c).display, r.width > 100 && r.height > 100]; }""")
        self.assertEqual(shown, ["block", "1", "block", True])
        self.press("ArrowLeft", 150)
        self.assertEqual(self.state()["card"], "")
        self.press("Enter", 600)
        self.assertEqual(self.state()["theme"], "")
        # a short press of Back does not open it
        self.press("Escape", 400)
        self.assertFalse(self.state()["open"])

    # Stylesheets that put the picker out of sight without touching it, and three that go for its box
    # with properties nothing locks. Each one passes the bridge's check, as it should: a theme may
    # style the whole page. What keeps the picker in sight is that the theme's stylesheet is off
    # while the picker is open (themes.js mute()).
    OUT_OF_SIGHT = [
        ("body-gone", "html.themed body { display: none !important; }"),
        ("body-clear", "html.themed body { opacity: 0 !important; }"),
        ("body-away", "html.themed body { transform: translateX(300vw) !important; }"),
        ("page-gone", "html.themed { display: none !important; }"),
        ("page-tiny", "html.themed { font-size: 0.01px !important; }"),
        ("box-skipped", "html.themed #theme-pick { content-visibility: hidden !important; }"),
        ("box-shrunk", "html.themed #theme-pick { scale: 0 !important; }"),
        ("box-away", "html.themed #theme-pick { translate: 300vw 0 !important; }"),
    ]
    SEEN = """() => { const h = document.getElementById('theme-pick'), r = h && h.shadowRoot, t = r && r.querySelector('.thp-title'), c = r && r.querySelector('.thp-card.thp-focus');   // the card the picker opened on
      if (!c || !t) return null;
      const b = c.getBoundingClientRect(), how = { checkOpacity: true, checkVisibilityCSS: true };
      const top = document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2);
      return { drawn: c.checkVisibility(how) && t.checkVisibility(how), on_screen: b.x >= 0 && b.y >= 0 && b.right <= innerWidth && b.bottom <= innerHeight,
        full_size: b.width > 300 && b.height > 200 && parseFloat(getComputedStyle(t).fontSize) > 30, on_top: top ? top.id : null,
        stylesheet: [...document.querySelectorAll('link[data-couch-theme]')].map(l => l.media) }; }"""

    def test_a_theme_that_hides_the_whole_page_does_not_hide_the_picker(self):
        folder = tempfile.mkdtemp(prefix="couchtv-themes-hide-")
        self.addCleanup(shutil.rmtree, folder, True)
        folders = list(EXAMPLES)
        for name, css in self.OUT_OF_SIGHT:
            d = os.path.join(folder, name)
            os.mkdir(d)
            with open(os.path.join(d, "theme.json"), "w", encoding="utf-8") as f:
                json.dump({"name": name}, f)
            with open(os.path.join(d, "theme.css"), "w", encoding="utf-8") as f:
                f.write(css)
            folders.append(d)
        listed = tool.listed(folders)
        self.assertEqual(len(listed["list"]), len(folders), "every one of these stylesheets passes the bridge's check")
        with tool.serve(folders) as base:
            for i, (name, css) in enumerate(self.OUT_OF_SIGHT):
                with self.subTest(theme=name):
                    ctx = self.browser.new_context(viewport={"width": 1920, "height": 1080})
                    try:
                        ctx.add_init_script("window.COUCH_THEMES = " + json.dumps(dict(listed, default=name)) + ";")
                        page = ctx.new_page()
                        errors = []
                        page.on("pageerror", lambda e: errors.append(str(e)))
                        page.goto(base + HOME + "&reset=1", wait_until="networkidle")
                        page.wait_for_function("window.CouchThemes && CouchThemes.current() === %s && !document.documentElement.classList.contains('th-wait')" % json.dumps(name))
                        page.wait_for_timeout(500)
                        self.assertEqual(page.evaluate("[...document.querySelectorAll('link[data-couch-theme]')].map(l => l.media)"), [""], "the theme is on")
                        if i < 2:   # the way in a person has: Back held for three seconds, then let go
                            page.keyboard.down("Escape")
                            page.wait_for_timeout(3200)
                            page.keyboard.up("Escape")
                        else:       # the same picker, without the wait
                            page.evaluate("CouchThemes.open()")
                        page.wait_for_timeout(400)
                        self.assertTrue(page.evaluate("CouchThemes.isOpen()"))
                        self.assertEqual(page.evaluate(self.SEEN), {"drawn": True, "on_screen": True, "full_size": True, "on_top": "theme-pick",
                                                                    "stylesheet": ["not all"]})
                        # Back closes it and the theme is as it was, for better or worse
                        page.keyboard.press("Escape")
                        page.wait_for_timeout(300)
                        self.assertEqual(page.evaluate("[CouchThemes.isOpen(), CouchThemes.current(), [...document.querySelectorAll('link[data-couch-theme]')].map(l => l.media)]"),
                                         [False, name, [""]])
                        # and from the picker, No theme: the home is back
                        page.evaluate("CouchThemes.open()")
                        page.wait_for_timeout(300)
                        for _ in range(16):
                            if page.evaluate("document.getElementById('theme-pick').shadowRoot.querySelector('.thp-card.thp-focus').getAttribute('data-id')") == "":
                                break
                            page.keyboard.press("ArrowLeft")
                            page.keyboard.press("ArrowUp")
                            page.wait_for_timeout(60)
                        page.keyboard.press("Enter")
                        page.wait_for_timeout(600)
                        back = page.evaluate("""() => ({ theme: CouchThemes.current(), sheets: document.querySelectorAll('link[data-couch-theme]').length,
                          home: document.getElementById('grid').checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }),
                          font: parseFloat(getComputedStyle(document.documentElement).fontSize) })""")
                        self.assertEqual(back, {"theme": "", "sheets": 0, "home": True, "font": 16})
                        self.assertEqual(errors, [])
                    finally:
                        ctx.close()

    def test_a_theme_the_home_can_not_start_with_is_set_aside(self):
        # a script error while the home starts with Mono on (its home settings make it a watched start)
        self.ctx.add_init_script("""if (localStorage.getItem('test.boom')) { localStorage.removeItem('test.boom');
          const iv = setInterval(() => { if (document.documentElement.classList.contains('th-example-mono')) { clearInterval(iv); throw new Error('boom'); } }, 20); }""")
        self.page.evaluate("localStorage.setItem('test.boom', '1')")
        self.pick("example-mono")
        self.page.wait_for_function("localStorage.getItem('couchtv.themes.bad') !== null", timeout=15000)
        self.settle()
        st = self.state()
        self.assertEqual((st["classes"], st["theme"]), ([], ""), "the home starts without the theme that failed")
        self.assertEqual(self.errors, ["boom"])
        # the picker says so, and choosing it again gives it another try
        self.to_theme_button()
        self.press("Enter", 400)
        subs = self.page.evaluate("[...document.getElementById('theme-pick').shadowRoot.querySelectorAll('.thp-card')].map(c => (c.querySelector('.thp-sub') || {}).textContent || '')")
        self.assertEqual(subs[3], "Did not start last time. OK tries it again.")
        self.press("Escape", 300)
        self.pick("example-mono")
        self.settle()
        self.assertEqual(self.state()["theme"], "example-mono")
        self.assertIsNone(self.page.evaluate("localStorage.getItem('couchtv.themes.bad')"))

    def test_a_theme_that_is_not_what_it_should_be_changes_nothing(self):
        bad = {"list": [{"id": "x", "name": "X", "home": {"scenes": "night", "dock_size": "many", "video_url": "https://e.example/a.mp4"},
                         "icons": {"com.netflix.ninja": "../../app.js"}, "look": "loop", "video": "a.exe"},
                        {"id": "../evil", "name": "E"}, "nonsense", None],
               "default": "x", "people": {"*": {"not": "a string"}}}
        self.ctx.add_init_script("window.COUCH_THEMES = " + json.dumps(bad) + ";")
        self.page.goto(self.base + HOME + "&reset=1", wait_until="networkidle")
        self.settle()
        got = self.page.evaluate("CouchThemes.list()")
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["home"], got[0]["icons"], got[0]["look"], got[0]["video"]), ({}, {}, "", ""))
        self.assertEqual(self.state()["theme"], "x")
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
