"""Themes for the TV home (this fork only; docs/THEMES.md).

A theme is a folder in tv-home/web/themes/: theme.json (its name and a few settings), theme.css,
and the pictures, icons, fonts and video it uses. A theme is data, never code: nothing in a theme
folder is run, here or on the TV. Its stylesheet is read here first (css_problem): one that loads
anything from outside the theme's own folder is left out, because a link to somewhere else would
tell a stranger about the TV and what is on it. The folder itself is looked over first too
(tree_problem): plain files and folders only, so nothing in it can stand for a file kept elsewhere.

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
import errno
import json
import logging
import os
import re
import stat
import tempfile
import threading
import time

import config

log = logging.getLogger("bridge")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
THEMES_DIR = os.path.join(ROOT, "tv-home", "web", "themes")
PICKS = os.path.join(config.DATA, "themes.json")   # {"people": {"<person id>": "<theme id>" or ""}}

EVERYONE = "*"          # the "person" of a home with no people
MAX_THEMES = 100
MAX_JSON = 64 * 1024    # a theme.json larger than this is not a theme.json
MAX_CSS = 1024 * 1024   # and a stylesheet larger than this is not read
MAX_FILES = 500         # files and folders in one theme, all told
MAX_DEPTH = 3           # folders inside folders in a theme: as deep as FILE below can name a file
VIDEO = (".mp4", ".webm")
# What a theme is made of, by the end of the file's name: a stylesheet, its settings, pictures, fonts,
# video, and a note to the reader. Nothing a browser would open as a page of its own (.html, .xhtml,
# .xml, .js, .pdf, a name with no ending).
KINDS = (".css", ".json", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".svg", ".ico",
         ".woff", ".woff2", ".ttf", ".otf", ".md", ".txt") + VIDEO
# Sent with every file from themes/. A theme's file is somebody else's: opened by its own address
# (a link somebody follows, a frame in another page) an .svg is a page, and a page from this address
# may read config.js. "sandbox" gives such a page no script and no place of its own, and nosniff
# keeps the browser from deciding a picture is something else. A stylesheet, picture or font the
# home loads is not a page, and is not changed by this.
SAFE_HEADERS = {"Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:",
                "X-Content-Type-Options": "nosniff"}
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
# a file inside the theme's own folder: no "..", no leading dot or slash, at most three folders deep
FILE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*(/[A-Za-z0-9_][A-Za-z0-9._-]*){0,3}")
# a file's or folder's own name, anywhere in a theme: what every program on the way to the TV reads the same
NAME = re.compile(r"[A-Za-z0-9._ -]{1,100}")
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
_listed = {"at": 0.0, "ids": frozenset()}   # listed_ids(): for a second or two


class Refused(Exception):
    """A theme folder, or one of its two files, that is not what a theme's is. The words say why."""


def _shown(name):
    """A file's name as it goes into a log line: somebody else chose it."""
    return re.sub(r"[^\x20-\x7e]", "?", name)[:80]


def tree_problem(folder):
    """Why a theme's folder is not used, in words, or "" when it is fine.

    A theme holds plain files and folders, nothing else. A link in it would stand for a file kept
    somewhere else: the stylesheet could name it, and server.py's static_handler serves what a link
    points to, anywhere in the TV home's folder. A pipe or a device is not a file at all: opening a
    pipe waits for ever, and a device has no end to read to. So none of them is let in, whether or
    not anything names it. Names are plain too (NAME): server.py's h_tv_manifest stops, for every
    TV, on a name that is not UTF-8. A file with a second name elsewhere (a hard link) is the same
    file as one outside the theme, so it is not let in either, and an .svg is read through
    (svg_problem): it is the one kind of picture that can hold script. The walk is short on purpose: at most MAX_FILES names,
    MAX_DEPTH folders deep."""
    count = 0
    todo = [(folder, 0, "")]
    while todo:
        path, depth, rel = todo.pop()
        with os.scandir(path) as it:
            for e in it:
                count += 1
                if count > MAX_FILES:
                    return "it has more than %d files and folders" % MAX_FILES
                name = _shown(rel + e.name)
                if not NAME.fullmatch(e.name):
                    return name + ": names in a theme are letters, digits, dot, dash, underscore and space, at most 100"
                if e.is_symlink():
                    return name + " is a link: a theme holds plain files and folders only"
                if e.is_dir(follow_symlinks=False):
                    if depth >= MAX_DEPTH:
                        return name + ": folders in a theme go %d deep at most" % MAX_DEPTH
                    todo.append((e.path, depth + 1, rel + e.name + "/"))
                elif not e.is_file(follow_symlinks=False):
                    return name + " is not a plain file (a pipe, a device or a socket): a theme holds plain files and folders only"
                elif not e.name.lower().endswith(KINDS) and e.name != ".DS_Store":   # a Mac leaves that one in every folder
                    return name + ": a theme holds stylesheets, pictures, fonts and video (%s)" % " ".join(KINDS)
                else:
                    st = e.stat(follow_symlinks=False)
                    if st.st_nlink != 1:
                        return name + " has a second name somewhere else (a hard link): a theme holds its own files only"
                    if e.name.lower().endswith(".svg"):
                        problem = _svg_file_problem(path, e.name, st)
                        if problem:
                            return name + ": " + problem
    return ""


MAX_SVG = 512 * 1024
_SVG_NS = "{http://www.w3.org/2000/svg}"
_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
# what a drawing is made of: shapes, text, gradients, masks, filters. Nothing that runs (script),
# holds another document (foreignObject, image, iframe), goes somewhere (a) or changes an
# attribute over time (animate, set: they can write a link).
_SVG_PARTS = frozenset("""svg g defs symbol use path rect circle ellipse line polyline polygon text tspan title desc
    metadata linearGradient radialGradient stop clipPath mask pattern filter style feGaussianBlur feOffset feBlend
    feColorMatrix feComposite feFlood feMerge feMergeNode feDropShadow feTurbulence feDisplacementMap feMorphology
    feComponentTransfer feFuncR feFuncG feFuncB feFuncA""".split())
# namespaces a drawing program leaves its own notes in: a browser does nothing with them
_SVG_NOTES = ("{http://www.inkscape.org/namespaces/inkscape}", "{http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd}",
              "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}", "{http://purl.org/dc/elements/1.1/}",
              "{http://creativecommons.org/ns#}", "{http://www.w3.org/XML/1998/namespace}")
_SVG_ID = re.compile(r"#[A-Za-z0-9_.:-]+")
_svg_seen = {}           # (path, size, mtime, inode) -> svg_problem's answer, so a file is read once


def svg_problem(text):
    """Why an .svg is not used, in words, or "" when it is a plain drawing.

    An .svg is a document: opened by its own address it runs any script in it, from the address of
    the TV home (on the bridge, and in the TV's saved copy, which sends no headers of its own). So
    a theme's .svg may hold only what a drawing is made of. This is a list of what is allowed, not
    of what is not: the parts in _SVG_PARTS, no attribute that starts with "on", links only to an
    id in the same file, styles that pass css_problem."""
    import xml.etree.ElementTree as ET
    if _CSS_CONTROL.search(text):
        return "it has control characters in it"
    # only the XML declaration itself, and only one that says UTF-8 or nothing: <?xml-stylesheet ...?>
    # starts with the same letters and is a way to load a stylesheet (XSLT runs script), and another
    # encoding would have the browser read other text than was checked here
    body = re.sub(r"\A\ufeff?<\?xml\s+version\s*=\s*[\"']1\.[01][\"'](?:\s+encoding\s*=\s*[\"']utf-8[\"'])?"
                  r"(?:\s+standalone\s*=\s*[\"'](?:yes|no)[\"'])?\s*\?>", "", text, count=1, flags=re.I)
    low = body.lower()
    for bad, why in (("<!doctype", "a DOCTYPE"), ("<!entity", "an ENTITY"), ("<?", "a processing instruction"), ("<![", "a CDATA section")):
        if bad in low:
            return "it has %s in it: a theme's .svg is a plain drawing" % why
    try:
        root = ET.fromstring(body)
    except Exception:
        return "it is not well formed XML"
    if root.tag != _SVG_NS + "svg":
        return "it is not an <svg> drawing"
    for el in root.iter():
        tag = el.tag if isinstance(el.tag, str) else ""
        if tag.startswith(_SVG_NOTES):
            pass
        elif not tag.startswith(_SVG_NS) or tag[len(_SVG_NS):] not in _SVG_PARTS:
            return "it has <%s> in it: a theme's .svg is a plain drawing (shapes, text, gradients, masks, filters)" % _shown(tag.rpartition("}")[2])
        if tag == _SVG_NS + "style":
            problem = css_problem(el.text or "") or ("it has parts inside <style>" if len(el) else "")
            if problem:
                return "its <style>: " + problem
        for name, value in el.attrib.items():
            local = name.rpartition("}")[2].lower()
            if local.startswith("on"):
                return "it has the attribute %s: a theme's .svg runs nothing" % _shown(local)
            if local == "href" or name == _XLINK_HREF:
                if not (name in ("href", _XLINK_HREF) and tag == _SVG_NS + "use" and _SVG_ID.fullmatch(value.strip())):
                    return "it has a link in it (href): only <use href=\"#id\"> is allowed"
                continue
            if local == "src":
                return "it has the attribute src"
            flat = _css_unescape(value).lower()
            if "javascript:" in re.sub(r"\s+", "", flat) or css_problem(value) or re.search(r"url\(\s*(?:[\"']\s*)?(?![#\"'])", flat):
                return "its attribute %s names something outside the drawing" % _shown(local)
    return ""


def _svg_file_problem(folder, name, st):
    """svg_problem for one file in a theme, remembered until the file changes."""
    key = (os.path.join(folder, name), st.st_size, st.st_mtime_ns, st.st_ino)
    if key not in _svg_seen:
        if len(_svg_seen) > 4000:
            _svg_seen.clear()
        try:
            _svg_seen[key] = svg_problem(_text(folder, name, MAX_SVG))
        except Refused as e:
            _svg_seen[key] = str(e)
        except UnicodeDecodeError:
            _svg_seen[key] = "it is not UTF-8 text"
    return _svg_seen[key]


def _text(folder, name, limit):
    """The text of theme.json or theme.css, as UTF-8. Raises Refused when it is not a plain file of
    at most limit bytes.

    Opened without following a link and without waiting (opening a pipe the ordinary way waits for
    somebody to write to it, for ever), read only once it is known to be a plain file, and never past
    limit: a file's size is asked of the open file, not of its name, and the read stops at the limit
    whatever the size said."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(os.path.join(folder, name), flags)
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise Refused(name + " is a link: a theme holds plain files and folders only") from None
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Refused(name + " is not a plain file")
        if st.st_nlink != 1:
            raise Refused(name + " has a second name somewhere else (a hard link)")
        if st.st_size > limit:
            raise Refused(name + " is too big")
        parts, got = [], 0
        while got <= limit:
            chunk = os.read(fd, min(65536, limit + 1 - got))
            if not chunk:
                break
            parts.append(chunk)
            got += len(chunk)
    finally:
        os.close(fd)
    if got > limit:
        raise Refused(name + " is too big")
    return b"".join(parts).decode("utf-8")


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
_CSS_OK = re.compile(_CSS_FILE + r"|#[A-Za-z0-9_-]+|data:(?:image|font|application)/[a-z0-9.+-]+;base64,[A-Za-z0-9+/=]+")
_CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})[ \t\r\n\f]?|(\r\n|[\s\S]))")
_CSS_SPACE = " \t\r\n\f"
_CSS_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")


def _css_unescape(text):
    """The stylesheet with CSS's backslash escapes read as the browser reads them (u\\72l( is url()."""
    def one(m):
        if m.group(1):
            n = int(m.group(1), 16)
            return chr(n) if 0 < n <= 0x10FFFF and not 0xD800 <= n <= 0xDFFF else "\ufffd"
        return "" if m.group(2) in ("\n", "\r", "\r\n", "\f") else m.group(2)
    return _CSS_ESCAPE.sub(one, text)


def _css_url_value(low, i):
    """What one url( holds, from just after its bracket, or None when it is not a plain url(...).
    Plain string searches, no pattern: each character is looked at a fixed number of times, so a
    stylesheet written to be slow to check is not."""
    n = len(low)
    while i < n and low[i] in _CSS_SPACE:
        i += 1
    if i < n and low[i] in "\"'":
        end = low.find(low[i], i + 1)
        if end < 0:
            return None
        value, i = low[i + 1:end], end + 1
    else:
        start = i
        while i < n and low[i] not in _CSS_SPACE and low[i] not in "\"'()":
            i += 1
        value = low[start:i]
    while i < n and low[i] in _CSS_SPACE:
        i += 1
    return value if i < n and low[i] == ")" else None


def css_problem(text):
    """Why a theme's stylesheet is not used, in words, or "" when it is fine.

    A theme keeps everything it shows in its own folder. A stylesheet that names an outside address
    would have the TV fetch it (telling whoever runs that address about this TV, and with the right
    selectors about what is on its screen), and would stop working with the internet off. This is a
    check of the whole text, on purpose: comments and quoted text count too, since working out what
    a browser treats as a comment is exactly where a careful check goes wrong.

    The text is the file read as UTF-8 (installed() refuses a file that is not). @charset and control
    characters are refused so the TV's browser can not be told to read the same bytes another way."""
    if _CSS_CONTROL.search(text):
        return "it has control characters in it: a stylesheet is plain UTF-8 text"
    # line ends as the browser makes them before it reads anything else: CR LF, CR and FF are one
    # LF. Without this, "\\72" + CR LF is read here as an escape, a CR and a stray LF, and by the
    # browser as the escape alone: u\\72 CR LF l( is url( there and was not here.
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")
    low = _css_unescape(text).lower()
    if _CSS_CONTROL.search(low):
        return "it has control characters in it: a stylesheet is plain UTF-8 text"
    if "@charset" in low:
        return "it uses @charset: a theme's stylesheet is always UTF-8"
    if "@import" in low:
        return "it uses @import: a theme is one stylesheet"
    for fn in ("image-set(", "src(", "image("):   # the functions that take an address as plain quoted text
        if fn in low:
            return "it uses " + fn + "...): name each picture with url(...)"
    at = low.find("://")
    if at >= 0:
        shown = low[max(0, at - 12):at + 48].split()
        return "it names an outside address (" + " ".join(shown)[:60] + "): a theme keeps everything in its own folder, links in comments too"
    for quote in ("\"", "'"):
        at = low.find(quote)
        while at >= 0:
            rest = low[at + 1:at + 66].lstrip(_CSS_SPACE)
            if rest.startswith("//"):
                return "it names an outside address (//...): a theme keeps everything in its own folder"
            at = low.find(quote, at + 1)
    at = low.find("url(")
    while at >= 0:
        value = _css_url_value(low, at + 4)
        if value is None or ".." in value or not _CSS_OK.fullmatch(value):
            return "url() may only name a file in the theme's own folder: " + low[at:at + 70].replace("\n", " ")
        at = low.find("url(", at + 4)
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


def _read(theme_id, folder):
    """(theme, "") for one theme folder, or (None, why not). The stylesheet is read as strict UTF-8:
    a file in another encoding is an error here, not a second way to read it."""
    if os.path.islink(folder):
        return None, "it is a link, not a folder"
    problem = tree_problem(folder)
    if problem:
        return None, problem
    try:
        raw = json.loads(_text(folder, "theme.json", MAX_JSON))
        theme = clean(theme_id, raw, folder)
        if not theme:
            return None, "no theme.css in it, or theme.json is not an object"
        problem = css_problem(_text(folder, "theme.css", MAX_CSS))
    except Refused as e:
        return None, str(e)
    return (None, "theme.css: " + problem) if problem else (theme, "")


def installed():
    """The themes in tv-home/web/themes/, by name. The two files are read again only when one has
    changed; each folder is looked over every time (tree_problem: a list of names, no file is opened),
    so a link put into a theme later takes it off the list as well."""
    names = _folders()
    sig = []
    for n in names:
        folder = os.path.join(THEMES_DIR, n)
        for f in ("theme.json", "theme.css"):
            try:
                st = os.lstat(os.path.join(folder, f))
                sig.append((n, f, st.st_mtime_ns, st.st_size, st.st_mode))
            except OSError:
                sig.append((n, f, None, None, None))
        try:
            sig.append((n, "link" if os.path.islink(folder) else tree_problem(folder)))
        except OSError as e:
            sig.append((n, type(e).__name__))
    with _lock:
        if _cache["sig"] == sig:
            return [dict(t) for t in _cache["list"]]
    out = []
    for n in names:
        folder = os.path.join(THEMES_DIR, n)
        try:
            theme, problem = _read(n, folder)
        except Exception as e:   # a file that can not be read, is not UTF-8, is nested too deep: this theme only
            theme, problem = None, "%s: %s" % (type(e).__name__, e)
        if theme:
            out.append(theme)
        else:
            log.warning("themes: %s is left out: %s", n, problem)
    out.sort(key=lambda t: (t["name"].lower(), t["id"]))
    with _lock:
        _cache["sig"], _cache["list"] = sig, out
    return [dict(t) for t in out]


def listed_ids():
    """The ids of the themes on the list, kept for two seconds: asked once for every file the TV
    home serves from themes/ and for every file in the TV's saved copy, which is too often to look
    every folder over each time."""
    now = time.monotonic()
    if now - _listed["at"] > 2 or _listed["at"] == 0:
        _listed["ids"], _listed["at"] = frozenset(t["id"] for t in installed()), now
    return _listed["ids"]


def left_out(rel):
    """True for what the TV home must not hand out from themes/ (rel: a path inside the TV home's
    folder). A theme that is not on the list is left out whole: its files, and its folder too,
    since server.py's static_handler answers a folder's address with the index.html in it, wherever
    a link by that name points. Directly in themes/ only a plain file with a plain name (the
    README) is let through; a folder's own address is never needed, a listed theme's neither."""
    parts = rel.split("/")
    if parts[0] != "themes" or len(parts) < 2:
        return False
    if len(parts) > 2:
        return parts[1] not in listed_ids()
    try:
        st = os.lstat(os.path.join(THEMES_DIR, parts[1]))      # a note (the README), its own file, nothing else
        return not (NAME.fullmatch(parts[1]) and parts[1].lower().endswith((".md", ".txt")) and stat.S_ISREG(st.st_mode) and st.st_nlink == 1)
    except OSError:
        return True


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
            try:
                out["themes"] = state()
            except Exception:   # whatever is wrong with a theme, the home still gets its config.js
                log.exception("themes: could not be listed; the home starts without them")
                out["themes"] = {"list": [], "default": "", "people": {}}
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
    # The files of a theme that is not on the list are left out as well (left_out): h_tv_manifest
    # walks the whole folder, and would hand every TV a link's target, or stop on a link to nothing.
    if not getattr(bridge.offline_skips, "with_themes", False):
        upstream_skips = bridge.offline_skips

        def offline_skips(rel):
            return upstream_skips(rel) or (rel.startswith("themes/") and (rel.endswith(VIDEO) or left_out(rel)))
        offline_skips.with_themes = True
        bridge.offline_skips = offline_skips

    from aiohttp import web   # here, not at the top: scripts/theme.py uses this file without the bridge's packages
    # The list itself is made here, not by server.py's h_tv_manifest: that one walks every folder
    # before it asks about any file (sorted(os.walk(...))), so a left-out theme nested a thousand
    # folders deep stopped the list for every TV, and so did a link to nothing or a name that is
    # not UTF-8 anywhere in the TV home's folder. This walk never goes into a folder under themes/
    # that is not a listed theme, and passes over a file it can not stat or name. Same answer
    # otherwise: keep it in step with h_tv_manifest when taking a new upstream version.
    async def h_tv_manifest(request):
        import hashlib
        top = bridge.LAUNCHER_DIR
        themes_dir = os.path.join(top, "themes")
        ids = listed_ids()
        rows = []
        for dirpath, dirs, names in os.walk(top):
            if dirpath == themes_dir:
                dirs[:] = [d for d in dirs if d in ids]
            for n in names:
                full = os.path.join(dirpath, n)
                rel = os.path.relpath(full, top).replace(os.sep, "/")
                try:
                    rel.encode()
                    if n.startswith(".") or bridge.offline_skips(rel):
                        continue
                    st = os.stat(full)
                except (OSError, ValueError):
                    continue
                rows.append((rel, st.st_size, int(st.st_mtime)))
        files, h = [], hashlib.sha256()
        for rel, size, mtime in sorted(rows):
            files.append({"path": rel, "size": size})
            h.update(f"{rel}:{size}:{mtime}\n".encode())
        cj = bridge._config_js().encode()
        files.append({"path": "config.js", "size": len(cj)})
        h.update(cj)
        return web.json_response({"ok": True, "version": h.hexdigest()[:16], "files": files},
                                 headers={"Cache-Control": "no-cache"})
    h_tv_manifest.with_themes = True
    bridge.h_tv_manifest = h_tv_manifest      # make_app adds the route after this runs, by this name

    # ... and they are not served either. static_handler serves any file in the TV home's folder, a
    # link's target included. The path is judged as the file it names (dots and doubled slashes
    # worked out), by where that file sits, not by what a link there points to.
    web_dir = os.path.normpath(bridge.LAUNCHER_DIR)

    @web.middleware
    async def only_listed_themes(request, handler):
        path = request.path
        if path.startswith("/tv/"):
            # The file the handler will open, worked out exactly as static_handler works it out (the
            # same join: a rest that starts with / is taken as a whole path, as os.path.join takes
            # it), judged twice: by its name, and by where it really is once links are followed.
            joined = os.path.join(web_dir, path[4:])
            real_dir = os.path.realpath(web_dir)
            for base, target in ((web_dir, os.path.normpath(joined)), (real_dir, os.path.realpath(joined))):
                if target.startswith(base + os.sep) and left_out(os.path.relpath(target, base).replace(os.sep, "/")):
                    raise web.HTTPNotFound()
            # static_handler answers a folder's address with its index.html and does not look again
            # at where that is: a link by that name is followed out of the TV home's folder. Any folder.
            target = os.path.realpath(joined)
            index = os.path.join(target, "index.html")
            if os.path.isdir(target) and os.path.lexists(index) and not os.path.realpath(index).startswith(real_dir + os.sep):
                raise web.HTTPNotFound()
            if target.startswith(os.path.join(real_dir, "themes") + os.sep):
                resp = await handler(request)
                for k, v in SAFE_HEADERS.items():
                    resp.headers[k] = v
                return resp
        return await handler(request)
    if not any(getattr(m, "__name__", "") == "only_listed_themes" for m in app.middlewares):
        app.middlewares.append(only_listed_themes)

    app.router.add_get("/api/themes", h_get)
    app.router.add_post("/api/themes", h_set)
    log.info("themes: %d installed in %s", len(installed()), THEMES_DIR)
