"""Themes for the TV home (this fork only; docs/THEMES.md).

A theme is a folder in tv-home/web/themes/: theme.json (its name and a few settings), theme.css,
and the pictures, icons, fonts and video it uses. A theme is data, never code: nothing in a theme
folder is run, here or on the TV. Its stylesheet is read here first (css_problem): one that loads
anything from outside the theme's own folder is left out, because a link to somewhere else would
tell a stranger about the TV and what is on it.

This module reads the theme.json files, remembers who uses which theme (bridge/data/themes.json)
and hands both to the TV home in config.js, as COUCH_CONFIG.themes. The files themselves are served
like every other file of the TV home (server.py static_handler), and the TV's saved copy has them
(h_tv_manifest walks the whole folder), so themes work with this computer off.

server.py and config.py are not changed for it: bridge/private_routes.py, the file server.py loads
"your own extras" from, calls register().

    GET  /api/themes                         -> {"ok": true, "themes": {"list": [...], "default": "", "people": {...}}}
    POST /api/themes {"person": "sam", "theme": "ember"}   "" is no theme; "*" is a home with no people
"""
import contextlib
import json
import logging
import os
import re
import tempfile
import threading

import config

log = logging.getLogger("bridge")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
THEMES_DIR = os.path.join(ROOT, "tv-home", "web", "themes")
PICKS = os.path.join(config.DATA, "themes.json")   # {"people": {"<person id>": "<theme id>" or ""}}

EVERYONE = "*"          # the "person" of a home with no people
MAX_THEMES = 100
MAX_JSON = 64 * 1024    # a theme.json larger than this is not a theme.json
MAX_CSS = 1024 * 1024   # and a stylesheet larger than this is not read
VIDEO = (".mp4", ".webm")
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
# a file inside the theme's own folder: no "..", no leading dot or slash, at most three folders deep
FILE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*(/[A-Za-z0-9_][A-Za-z0-9._-]*){0,3}")
PKG = re.compile(r"[A-Za-z0-9_.]{1,200}")
TILES = ("gear", "more", "inputs", "screen")
LOOKS = ("night", "oled", "classic")
# The settings of home (docs/CONFIG.md) a theme may set, each with the values it may have: how the
# home looks, nothing else. No links, no lists of apps, no languages, nothing the bridge acts on.
# The same table as HOME_RULES in tv-home/web/themes.js (tests/test_themes.py keeps the two the same).
B = ["bool"]
HOME_RULES = {
    "scenes": ["ids"], "scene_seconds": ["int", 5, 3600], "scene_zoom": B,
    "glass": ["one", "on", "lite", "off"], "glass_amount": ["int", 1, 5], "glass_icons": B, "glass_focus": ["one", "colour", "glass"],
    "icon_set": ["one", "builtin", "line", "solid", "duotone", "tile", "glass", "playful", "mac"],
    "dock": ["one", "classic", "mac"], "dock_size": ["int", 1, 10], "dock_glass": ["one", "frosted", "liquid"], "dock_glide": B,
    "dock_banners": B, "moving_tiles": B, "clock": ["one", "12h", "24h"], "clock_style": ["one", "frosted", "liquid"],
    "clock_crisp": B, "clock_seconds": B, "clock_in_front": B, "show_clock": B, "date_bars": B, "keep_watching": B,
    "keep_watching_style": ["one", "card", "poster"], "greeting": B, "christmas_look": B,
    "ambient_weather": ["one", True, False, "snow", "rain"], "ambient_sun_grade": B,
    "nav_sound": ["one", "system", "soft", "off"], "text_scale": ["num", 1, 1.3], "high_contrast": B,
}

_lock = threading.Lock()
_cache = {"sig": None, "list": []}


def _file(folder, value):
    """value if it names a file that is really inside folder, else ""."""
    if not isinstance(value, str) or len(value) > 120 or ".." in value or not FILE.fullmatch(value):
        return ""
    base = os.path.realpath(folder)
    target = os.path.realpath(os.path.join(folder, value))
    return value if target.startswith(base + os.sep) and os.path.isfile(target) else ""


# ---- the stylesheet ----
# What url(...) may hold: a file in the theme's own folder, a place in the page (#id, for an SVG
# filter the page already has), or a small picture or font written into the stylesheet in base64.
_CSS_FILE = r"(?:\./)?[A-Za-z0-9_][A-Za-z0-9._-]*(?:/[A-Za-z0-9_][A-Za-z0-9._-]*){0,3}(?:\?[A-Za-z0-9._=&-]*)?(?:#[A-Za-z0-9_-]*)?"
_CSS_URL = re.compile(r"\s*(?:\"(?P<a>[^\"]*)\"|'(?P<b>[^']*)'|(?P<c>[^\s\"'()]*))\s*\)")
_CSS_OK = re.compile(_CSS_FILE + r"|#[A-Za-z0-9_-]+|data:(?:image|font|application)/[a-z0-9.+-]+;base64,[A-Za-z0-9+/=]+")
_CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})[ \t\r\n\f]?|(\r\n|[\s\S]))")


def _css_unescape(text):
    """The stylesheet with CSS's backslash escapes read as the browser reads them (u\\72l( is url()."""
    def one(m):
        if m.group(1):
            n = int(m.group(1), 16)
            return chr(n) if 0 < n <= 0x10FFFF and not 0xD800 <= n <= 0xDFFF else "\ufffd"
        return "" if m.group(2) in ("\n", "\r", "\r\n", "\f") else m.group(2)
    return _CSS_ESCAPE.sub(one, text)


def css_problem(text):
    """Why a theme's stylesheet is not used, in words, or "" when it is fine.

    A theme keeps everything it shows in its own folder. A stylesheet that names an outside address
    would have the TV fetch it (telling whoever runs that address about this TV, and with the right
    selectors about what is on its screen), and would stop working with the internet off. This is a
    check of the whole text, on purpose: comments and quoted text count too, since working out what
    a browser treats as a comment is exactly where a careful check goes wrong."""
    low = _css_unescape(text).lower()
    if "@import" in low:
        return "it uses @import: a theme is one stylesheet"
    for fn in ("image-set(", "src(", "image("):   # the functions that take an address as plain quoted text
        if fn in low:
            return "it uses " + fn + "...): name each picture with url(...)"
    m = re.search(r"[a-z][a-z0-9+.-]*://[^\s\"')]{0,60}", low)
    if m:
        return "it names an outside address (" + m.group(0) + "): a theme keeps everything in its own folder, links in comments too"
    if re.search(r"[\"']\s*//", low):
        return "it names an outside address (//...): a theme keeps everything in its own folder"
    for m in re.finditer(r"url\(", low):
        arg = _CSS_URL.match(low, m.end())
        value = next((g for g in arg.groups() if g is not None), "") if arg else None
        if value is None or ".." in value or not _CSS_OK.fullmatch(value.strip()):
            shown = low[m.start():m.start() + 70].replace("\n", " ")
            return "url() may only name a file in the theme's own folder: " + shown
    return ""


def _home_value(rule, v):
    """One home setting, or None when it is not what its rule allows (None is never a setting)."""
    kind = rule[0]
    if kind == "bool":
        return v if isinstance(v, bool) else None
    if kind == "one":
        return v if any(v is x or (not isinstance(x, bool) and not isinstance(v, bool) and v == x) for x in rule[1:]) else None
    if isinstance(v, bool):
        return None
    if kind == "int":   # 5.0 in a theme.json is 5, as it is for the TV
        return int(v) if isinstance(v, (int, float)) and v == v and abs(v) < 1e9 and v == int(v) and rule[1] <= v <= rule[2] else None
    if kind == "num":
        return v if isinstance(v, (int, float)) and v == v and rule[1] <= v <= rule[2] else None
    if kind == "ids":
        return list(v) if isinstance(v, list) and 1 <= len(v) <= 20 and all(isinstance(x, str) and ID.fullmatch(x) for x in v) else None
    return None


def clean(theme_id, raw, folder):
    """One theme as the TV home gets it, rebuilt from an allowed list: anything else in theme.json is
    left out. None when it is not a theme (no stylesheet, a bad id)."""
    if not isinstance(raw, dict) or not ID.fullmatch(theme_id) or not _file(folder, "theme.css"):
        return None
    name = raw.get("name") if isinstance(raw.get("name"), str) else ""
    name = re.sub(r"[\x00-\x1f\x7f]", " ", name).strip()[:40] or theme_id
    out = {"id": theme_id, "name": name}
    preview = _file(folder, raw.get("preview"))
    if preview:
        out["preview"] = preview
    video = _file(folder, raw.get("video"))
    if video.endswith(VIDEO):
        out["video"] = video
    if raw.get("look") in LOOKS:
        out["look"] = raw["look"]
    home = {}
    src = raw.get("home") if isinstance(raw.get("home"), dict) else {}
    for k, rule in HOME_RULES.items():
        v = _home_value(rule, src.get(k))
        if v is not None:
            home[k] = v
    if home:
        out["home"] = home
    icons = {}
    src = raw.get("icons") if isinstance(raw.get("icons"), dict) else {}
    for pkg in list(src)[:200]:
        if isinstance(pkg, str) and PKG.fullmatch(pkg) and _file(folder, src[pkg]):
            icons[pkg] = src[pkg]
    if icons:
        out["icons"] = icons
    src = raw.get("tiles") if isinstance(raw.get("tiles"), dict) else {}
    tiles = {k: src[k] for k in TILES if _file(folder, src.get(k))}
    if tiles:
        out["tiles"] = tiles
    return out


def _folders():
    try:
        with os.scandir(THEMES_DIR) as it:
            return sorted(e.name for e in it if e.is_dir() and ID.fullmatch(e.name))[:MAX_THEMES]
    except OSError:
        return []


def installed():
    """The themes in tv-home/web/themes/, by name. Read again only when a theme.json or theme.css has changed."""
    names = _folders()
    sig = []
    for n in names:
        for f in ("theme.json", "theme.css"):
            try:
                st = os.stat(os.path.join(THEMES_DIR, n, f))
                sig.append((n, f, st.st_mtime_ns, st.st_size))
            except OSError:
                sig.append((n, f, None, None))
    with _lock:
        if _cache["sig"] == sig:
            return [dict(t) for t in _cache["list"]]
    out = []
    for n in names:
        folder = os.path.join(THEMES_DIR, n)
        try:
            if os.path.getsize(os.path.join(folder, "theme.json")) > MAX_JSON:
                raise ValueError("theme.json is too big")
            with open(os.path.join(folder, "theme.json"), encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError) as e:
            log.warning("themes: %s is left out: %s", n, e)
            continue
        theme = clean(n, raw, folder)
        if not theme:
            log.warning("themes: %s is left out: no theme.css in it, or theme.json is not an object", n)
            continue
        try:
            if os.path.getsize(os.path.join(folder, "theme.css")) > MAX_CSS:
                raise ValueError("theme.css is too big")
            with open(os.path.join(folder, "theme.css"), encoding="utf-8") as f:
                problem = css_problem(f.read())
        except (OSError, ValueError) as e:
            problem = str(e)
        if problem:
            log.warning("themes: %s is left out: theme.css: %s", n, problem)
            continue
        out.append(theme)
    out.sort(key=lambda t: (t["name"].lower(), t["id"]))
    with _lock:
        _cache["sig"], _cache["list"] = sig, out
    return [dict(t) for t in out]


def _saved():
    try:
        with open(PICKS, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    people = data.get("people") if isinstance(data, dict) else None
    return {k: v for k, v in people.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(people, dict) else {}


def _write(people):
    folder = os.path.dirname(PICKS)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"people": people}, f, indent=1)
        os.replace(tmp, PICKS)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def state():
    """What the TV home gets: the installed themes, the house default, and each person's theme.
    config.json may set a start ("themes": {"default": "ember", "people": {"sam": "mono"}}); a
    choice made with the Theme button on the TV wins over it."""
    themes = installed()
    ids = {t["id"] for t in themes}
    cfg = config.CONFIG.get("themes") if isinstance(config.CONFIG.get("themes"), dict) else {}
    default = cfg.get("default") if cfg.get("default") in ids else ""
    people = {}
    for src in (cfg.get("people") if isinstance(cfg.get("people"), dict) else {}, _saved()):
        for who, theme in src.items():
            if isinstance(who, str) and (who == EVERYONE or who in config.PEOPLE_IDS) and (theme == "" or theme in ids):
                people[who] = theme
    return {"list": themes, "default": default, "people": people}


def pick(person, theme):
    """Remember one person's theme ("" for none). Raises ValueError with what was wrong."""
    if not isinstance(person, str) or not (person == EVERYONE or person in config.PEOPLE_IDS):
        raise ValueError("person must be " + ", ".join(config.PEOPLE_IDS) + " or *")
    if not isinstance(theme, str) or not (theme == "" or theme in {t["id"] for t in installed()}):
        raise ValueError("theme must be the id of an installed theme, or empty for none")
    with _lock:
        people = _saved()
        people[person] = theme
        _write(people)


def register(app, bridge):
    """Called by bridge/private_routes.py with the web app and the server module."""
    cfg = bridge.config
    if "theme" not in cfg.QUICK_IDS:       # the Theme quick button: an id missing there is dropped from Home settings
        cfg.QUICK_IDS.append("theme")
    if not getattr(cfg.public, "with_themes", False):
        upstream_public = cfg.public

        def public(tv_id=None):
            out = upstream_public(tv_id)
            out["themes"] = state()
            return out
        public.with_themes = True
        cfg.public = public

    async def h_get(request):
        return bridge.ok(themes=state())

    async def h_set(request):
        data = await bridge.body(request)
        try:
            pick(data.get("person"), data.get("theme"))
        except ValueError as e:
            raise bridge.ApiError(400, str(e))
        return bridge.ok(themes=state())

    # A theme's video is streamed, never copied to the TV: the saved copy of the home (h_tv_manifest)
    # leaves it out, as it leaves out the Loop look's. With this computer off a theme shows its still.
    if not getattr(bridge.offline_skips, "with_themes", False):
        upstream_skips = bridge.offline_skips

        def offline_skips(rel):
            return upstream_skips(rel) or (rel.startswith("themes/") and rel.endswith(VIDEO))
        offline_skips.with_themes = True
        bridge.offline_skips = offline_skips

    app.router.add_get("/api/themes", h_get)
    app.router.add_post("/api/themes", h_set)
    log.info("themes: %d installed in %s", len(installed()), THEMES_DIR)
