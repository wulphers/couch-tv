# Themes

This fork adds themes to the TV home: **each person can have their own theme**, the home puts it on
when that person is picked, and a **Theme** quick button opens a picker to change it. Upstream
couch-tv does not have this; everything about it is in the files listed under
[What this fork adds](#what-this-fork-adds).

A theme is a folder of data: a stylesheet, a small settings file and the pictures, icons, fonts and
video it uses. **Nothing in a theme folder is run**, on the TV or on the bridge.

It needs the bridge (option B, a computer at home that stays on, or the Docker container). The
themes travel to the TV inside the home's saved copy, so a theme that is on keeps showing when the
bridge is off; only its video does not.

## Using it

- **Pick a theme.** Put `theme` in the TV's quick buttons (`"quick": ["sleep", "theme"]` on the TV
  in `config.json`, or Home settings, Quick buttons). Press it: a picker shows every installed
  theme, with **No theme** first. Arrows move, OK chooses, Back closes. The choice belongs to the
  person who is on the couch, and the title says whose it is ("Theme for Sam").
- **Switch person, switch theme.** Picking another person (on the TV, the phone, or another TV)
  puts their theme on. Someone who has not chosen gets the house default, if there is one.
- **A way in that no theme can take away.** Hold **Back** for three seconds on the home and let
  go: the picker opens. While the picker is open the theme's stylesheet is switched off, all of it,
  so a theme that has hidden the whole page has not hidden the picker. It goes back on when the
  picker closes.
- A theme that only has a stylesheet goes on at once. One that also changes home settings, or the
  look, starts the home again (about as long as changing the look does).
- If the home can not start with a theme (a script error in the first seconds), that TV sets the
  theme aside and starts without it. The picker marks it "Did not start last time"; choosing it
  again gives it another try.

Choices are kept on the bridge, in `bridge/data/themes.json`. `config.json` can give a start:

```json
"themes": { "default": "ember", "people": { "sam": "mono" } }
```

`default` is the theme of anyone who has not chosen. A choice made on the TV wins over both.
In a home with no people the one choice is kept under `"*"`.

## A theme folder

```
tv-home/web/themes/ember/        the folder's name is the theme's id: a-z, 0-9 and -, at most 32
  theme.json                     its name and what it changes besides the stylesheet
  theme.css                      how the home looks with it
  preview.jpg                    the picture the picker shows (scripts/theme.py makes it)
  icons/…  fonts/…  loop.webm    whatever the stylesheet and theme.json name, up to three folders deep
```

**Plain files and folders only.** A theme folder with a link in it (a symlink), a pipe or a device
is left out whole, whether or not anything names that file: a link would stand for a file kept
somewhere else, and the bridge serves what a link points to. Folders go three deep at most, and a
theme has at most 500 files and folders. Their names are letters, digits, dot, dash, underscore
and space, at most 100 long. Every file is a stylesheet, a picture, a font, a video or a note:
`.css .json .jpg .jpeg .png .webp .gif .avif .svg .ico .woff .woff2 .ttf .otf .mp4 .webm .md .txt`.
A folder with anything else in it (an `.html` page, a script) is left out.

**An `.svg` is a plain drawing.** It is the one kind of picture that can hold script, and the TV's
saved copy would open it as a page. So an `.svg` in a theme may hold shapes, text, gradients,
clip paths, masks, patterns, filters and a `<style>`; no `<script>`, `<a>`, `<image>`,
`<foreignObject>` or animation, no `on...` attribute, no `DOCTYPE`, and links only to an id in the
same file (`<use href="#id">`, `fill="url(#id)"`). At most 512 KB. Export "plain SVG" from a drawing
program. A file kept under a second name somewhere else (a hard link) is not a theme's own file,
and leaves the theme out as a link does. The bridge looks every theme's folder over each time it
lists the themes, so a link put in later takes the theme off the list too.

A theme that is left out, for this or any other reason, is left out whole: it is not in the picker,
its files are not in the TV's saved copy, and the bridge answers "not found" for them.

### theme.json

Every key but `name` is optional. Anything not in this table is left out, without an error.

| Key | What it is |
| --- | --- |
| `name` | The name in the picker and on the Theme button. Up to 40 characters. |
| `preview` | A picture in the folder for the picker's card, 16:9. |
| `video` | An `.mp4` or `.webm` in the folder: a muted loop behind the home (see [A video](#a-video)). |
| `look` | `night`, `oled` or `classic`: the theme is drawn for that look and the home switches to it. |
| `home` | Home settings the theme needs, from the list below. |
| `icons` | Its own picture for an app, by Android package name: `{"com.netflix.ninja": "icons/netflix.svg"}`. |
| `tiles` | Its own picture for the home's own dock tiles: `gear` (Settings), `more` (More apps), `inputs`, `screen`. |

`home` takes these keys of `home` in [CONFIG.md](CONFIG.md), each checked for the values it may
have. They are the ones that only change how the home looks. A setting somebody made in Home
settings on the TV still wins over the theme's.

| Keys | Values |
| --- | --- |
| `scenes` | a list of scene ids, for example `["fog", "dawn"]` |
| `scene_seconds` | 5 to 3600 |
| `dock_size` | 1 to 10 |
| `glass_amount` | 1 to 5 |
| `text_scale` | 1 to 1.3 |
| `glass` | `on`, `lite`, `off` |
| `glass_focus` | `colour`, `glass` |
| `icon_set` | `builtin`, `line`, `solid`, `duotone`, `tile`, `glass`, `playful`, `mac` |
| `dock` | `classic`, `mac` |
| `dock_glass`, `clock_style` | `frosted`, `liquid` |
| `clock` | `12h`, `24h` |
| `keep_watching_style` | `card`, `poster` |
| `ambient_weather` | `true`, `false`, `snow`, `rain` |
| `nav_sound` | `system`, `soft`, `off` |
| `scene_zoom`, `glass_icons`, `dock_glide`, `dock_banners`, `moving_tiles`, `clock_crisp`, `clock_seconds`, `clock_in_front`, `show_clock`, `date_bars`, `keep_watching`, `greeting`, `christmas_look`, `ambient_sun_grade`, `high_contrast` | `true` or `false` |

A theme with a `home` or a `look` starts the home again when it goes on or off. Leave both out
when the stylesheet can do the job: the theme then swaps instantly.

### theme.css

While the theme is on, the page's `<html>` has the classes `themed` and `th-<id>`, next to the
look's own (`theme-night`, `theme-oled`, `theme-classic`). Start every rule with them:

```css
html.th-ember.theme-night .grid { background: rgba(23, 13, 10, 0.78); border-radius: 1rem; }
html.th-ember.theme-night .app.focus .face { box-shadow: 0 0 0 0.25rem #ff7a3d; }
```

That makes the rule stronger than the home's own, and says which look it was drawn for.

- **Sizes.** The home sets `1rem` to 1/120 of the screen's width: 16 px on a 1920 wide screen. Use
  `rem` (or `vw`/`vh`), never `px`, so the theme is the same on a 4K panel.
- **Parts of the Night look** the examples style: `.scenes .scene` (one per scene, `.on` for the
  one showing) with `.sbg` (the photo), `.shade`, `.gclock` (the glass clock) and `.fg` (the
  cut-out in front of the clock); `.scrim` (the wash over the scene); `.date`; `.grid` (the dock)
  with `.tile.app`, its `.face` (`.face.tool` on the home's own tiles) and `.label`; `.qbtn` (a
  quick button); `.people` (the people button); `.ncard` (a Keep watching card). Whatever has the
  remote has the class `.focus`. For anything else, open the preview below and look with the
  browser's inspector.
- **The remote must stay visible.** Give `.focus` a clear look on every kind of tile and button.
- **Everything comes from the theme's own folder.** `url(...)` may name a file in the folder
  (`url(img/wall.jpg)`), a small picture or font written into the stylesheet as
  `data:…;base64,…`, or `#id`. The bridge reads the stylesheet before it lists the theme and
  leaves the theme out if it finds `@import`, `image-set(`, an address with `://` or `//` anywhere
  (in a comment too), or a `url()` that leaves the folder. The reason is privacy as much as
  tidiness: a stylesheet that fetches from somewhere else tells that place about your TV, and with
  the right selectors about what is on its screen. It also keeps a theme working with the internet
  down. Fonts: put the `.woff2` in the folder and name it in `@font-face`.
- **Plain UTF-8 text.** No `@charset`, no control characters, at most 1 MB: the bridge and the
  TV's browser must read the very same text.
- Motion is fine (`@keyframes`, transitions). A TV's processor is small: animate `transform` and
  `opacity`, keep blurs (`backdrop-filter`) few, and try it on the TV.

### Icons

`icons` swaps an app's logo in the dock and in More apps for the theme's own picture; `tiles` does
it for the home's own tiles. Square pictures, SVG or PNG, at least 256 px. An app the theme has no
icon for keeps its own logo, so a full set needs one icon per app on the TV (the package names are
in the bridge's `/api/apps`, or on the TV under Settings, Apps).

### A video

`"video": "loop.webm"` plays one muted, looping video behind the home, just over the home's own
background and under the scenes. The video is streamed from the bridge and is **not** part of the
TV's saved copy, so plan for it being absent:

- the page has the class `th-video-on` only while the video is really playing;
- style a still picture for the rest of the time, and let the scene photos step aside when the
  class is there. `examples/themes/example-loop/theme.css` does exactly this in six lines.

Keep it short and light: 10 to 30 seconds, 1080p, H.264 `.mp4` or VP9 `.webm`, no sound track.

## Checking, previewing and installing a theme

```sh
.venv/bin/python scripts/theme.py check   path/to/ember      # what the bridge will make of it
.venv/bin/python scripts/theme.py preview path/to/ember      # writes ember/preview.jpg
```

`check` only reads. It says whether the theme will be listed, what of its `theme.json` is kept and
what is left out and why, and whether it goes on at once or with a restart. `preview` opens the
home's own preview with the theme on, in a browser on this computer, and saves the picture the
picker shows (it needs Playwright: `pip install -r tests/requirements.txt`, then
`playwright install chromium`).

To try a theme by hand, in your own browser:

```sh
.venv/bin/python scripts/theme.py serve path/to/ember path/to/mono
```

Open the address it prints. That is the home's own preview, with made up people and apps and the
themes you named in the Theme button's picker. Arrow keys are the remote's arrows, Enter is OK,
Escape is Back. It listens on this computer only.

**Install:** read the theme first (it is somebody else's stylesheet), run `check`, then copy the
folder to `tv-home/web/themes/<id>/` on the computer that runs the bridge. The bridge sees a new or
changed theme by itself; no restart. A TV picks it up the next time its home starts. In Docker,
mount a folder there so themes survive a new image:
`-v /path/to/themes:/app/tv-home/web/themes`.

**Remove:** delete the folder. Anyone who had that theme is back on the default.

## What this fork adds

| File | What |
| --- | --- |
| `tv-home/web/themes.js` | The TV side: puts a theme on the page, follows who is on the couch, the picker. |
| `tv-home/web/app.js` | Ten lines, each marked `this fork`: the Theme quick button, and three calls into `themes.js`. |
| `tv-home/web/index.html` | One `<script>` line. |
| `bridge/themes.py` | The bridge side: lists themes, checks them, remembers who uses which, `GET`/`POST /api/themes`. |
| `bridge/private_routes.py` | Four lines: the bridge's own hook for extras, used to load `themes.py`. `server.py` and `config.py` are unchanged. |
| `scripts/theme.py`, `examples/themes/`, `tests/test_themes*.py`, this page | The tool, three example themes, the tests. |

Upstream keeps `bridge/private_routes.py` out of git for each home's own code, so it is added here
with `git add -f`. `themes.py` puts itself in from there: it adds `theme` to the quick buttons the
bridge knows, adds `themes` to what `config.js` hands the TV, and keeps theme videos out of the
TV's saved copy, each by wrapping the one function of `server.py` or `config.py` that does it. Two
things it does in `server.py`'s place: it makes the list of files a TV saves (`h_tv_manifest`, so a
theme that is left out is never walked into), and it answers "not found" for a left-out theme's
files before the file handler sees the address.

**Taking a new upstream version:** merge or rebase onto the new tag. Only `app.js` and
`index.html` can conflict, and only at the marked lines; put them back by hand if they do
(`git grep -n "this fork" tv-home/web/app.js` shows all of them). Then run the tests below. If upstream
changed `h_tv_manifest` in `bridge/server.py`, make the same change to the one in `bridge/themes.py`.

**Tests:**

```sh
.venv/bin/python tests/test_themes.py            # the bridge side, and that the TV side agrees with it
.venv/bin/python tests/test_themes_browser.py    # the home in a real browser, driven like a remote
```

## What a theme can not do

- Run code. There is no place for a script in a theme, and nothing reads one. An effect that needs
  code (particles, a canvas) belongs in this repo, reviewed, as something a theme switches on.
- Have a file of its own opened as a page that runs code. A theme's `.svg` opened by its own address would be a page:
  the bridge sends every file from `themes/` with `Content-Security-Policy: sandbox`, so it runs nothing.
- Load anything from outside its folder (see `theme.css` above).
- Change what the home does: which apps there are, who the people are, the weather's place, the
  language, any address. `home` only takes the keys in the table.
- Keep anyone in it. A stylesheet can hide the whole page, the Theme button included; Back held
  for three seconds still opens the picker, and the picker shows, because the theme's stylesheet
  is off for as long as the picker is open.
- Stand for a file outside its folder: a folder with a link, a pipe or a device in it is no theme.

A theme can still make the home hard to use (white text on white, a dock moved off the screen, a
black page until someone holds Back). Look at a theme before installing it, as you would any file
from someone else.
