// Themes (this fork only; docs/THEMES.md). A theme is a folder in themes/ beside this file:
//   themes/<id>/theme.json   its name, its preview picture and a few settings
//   themes/<id>/theme.css    how the home looks with it, plus the pictures, icons and fonts it uses
// Each person can have their own theme: the home puts it on when that person is picked, and the
// Theme quick button opens a picker for whoever is on the couch.
//
// A theme is DATA, never code: nothing in a theme folder is run. A theme changes the page through
// its stylesheet and through the few settings checked below (clean()). The bridge hands the list of
// installed themes and who uses which in config.js (bridge/themes.py, COUCH_CONFIG.themes), so
// the saved copy of the home has them with the computer off too.
//
// app.js calls in at five places, and that is all it knows about themes:
//   readConfig():  CouchThemes.home(HOME, CFG, who) and CouchThemes.look(THEME)
//   the quick buttons: CouchThemes.any(), CouchThemes.button(esc), CouchThemes.open()
//   start():       CouchThemes.init({ who, people, api, restart, redraw, esc })
(function () {
  "use strict";
  var W = window, D = document;
  var MINE = "couchtv.themes.mine";   // choices made on this TV the bridge has not confirmed yet: { "<person id>": "<theme id>" or "" }
  var EVERYONE = "*";                 // the person key of a home with no people, and of the house default
  var ID = /^[a-z0-9][a-z0-9-]{0,31}$/;
  var FILE = /^[A-Za-z0-9_][A-Za-z0-9._-]*(\/[A-Za-z0-9_][A-Za-z0-9._-]*){0,3}$/;   // a file inside the theme's own folder
  var PKG = /^[A-Za-z0-9_.]{1,200}$/;
  // The home's own dock tiles a theme may draw, by what app.js dockHTML puts in data-pkg: the tile's
  // kind, or for Settings (the gear) Android's own Settings package.
  var TILES = { gear: ["gear", "com.android.tv.settings"], more: ["more"], inputs: ["inputs"], screen: ["screen"] };
  var LOOKS = ["night", "oled", "classic"];
  // The settings of home (docs/CONFIG.md) a theme may set: how the home looks, nothing else. No
  // links (video_url), no lists of apps, no languages, nothing the bridge acts on.
  var HOME_KEYS = ["scenes", "scene_seconds", "scene_zoom", "glass", "glass_amount", "glass_icons", "glass_focus", "icon_set",
    "dock", "dock_size", "dock_glass", "dock_glide", "dock_banners", "moving_tiles", "clock", "clock_style", "clock_crisp",
    "clock_seconds", "clock_in_front", "show_clock", "date_bars", "keep_watching", "keep_watching_style", "greeting",
    "christmas_look", "ambient_weather", "ambient_sun_grade", "nav_sound", "text_scale", "high_contrast"];
  var IDLE_MS = 60000;                // the picker closes by itself: the home is never left covered

  var H = null;          // what app.js handed over in init()
  var cur = null;        // the theme on the page now: its id, "" for none, null before the first one
  var booted = null;     // the theme the page started with (its home settings and look need a restart to change)
  var baseLook = "night";   // the look the page has with no theme (app.js hands it to look())
  var lastWho;           // who was on the couch the last time we looked
  var open = false, cards = [], at = 0, downs = {}, idleTimer = null;
  var sending = null, restarting = false;

  // ---------------- what is installed, and who uses which ----------------
  function source() {
    var s = W.COUCH_THEMES || (W.COUCH_CONFIG && W.COUCH_CONFIG.themes);   // COUCH_THEMES: a preview or a test puts its own in
    return s && typeof s === "object" ? s : {};
  }
  function file(v) { return typeof v === "string" && v.length <= 120 && FILE.test(v) && v.indexOf("..") < 0 ? v : ""; }
  function clean(raw) {
    if (!raw || typeof raw !== "object" || !ID.test(raw.id || "")) return null;
    var th = { id: raw.id, dir: "themes/" + raw.id + "/", name: String(raw.name || raw.id).slice(0, 40),
      css: file(raw.css) || "theme.css", preview: file(raw.preview), look: LOOKS.indexOf(raw.look) >= 0 ? raw.look : "",
      home: {}, icons: {}, tiles: {} };
    var h = raw.home && typeof raw.home === "object" ? raw.home : {};
    HOME_KEYS.forEach(function (k) {
      var v = h[k];
      if (typeof v === "boolean" || (typeof v === "number" && isFinite(v)) || (typeof v === "string" && v.length <= 40)) th.home[k] = v;
      else if (Array.isArray(v) && v.length <= 20 && v.every(function (x) { return typeof x === "string" && ID.test(x); })) th.home[k] = v.slice();
    });
    var ic = raw.icons && typeof raw.icons === "object" ? raw.icons : {};
    Object.keys(ic).slice(0, 200).forEach(function (p) { if (PKG.test(p) && file(ic[p])) th.icons[p] = file(ic[p]); });
    var ti = raw.tiles && typeof raw.tiles === "object" ? raw.tiles : {};
    Object.keys(TILES).forEach(function (k) { if (file(ti[k])) th.tiles[k] = file(ti[k]); });
    return th;
  }
  var listed = null, listedFrom = null;
  function list() {
    var raw = source().list;
    if (listed && listedFrom === raw) return listed;
    var seen = {};
    listed = (Array.isArray(raw) ? raw : []).map(clean).filter(function (th) {
      if (!th || seen[th.id]) return false;
      seen[th.id] = true;
      return true;
    }).slice(0, 100);
    listedFrom = raw;
    return listed;
  }
  function byId(id) { return id ? list().filter(function (th) { return th.id === id; })[0] || null : null; }

  function mine() {
    try { var m = JSON.parse(localStorage.getItem(MINE) || "{}"); return m && typeof m === "object" && !Array.isArray(m) ? m : {}; }
    catch (e) { return {}; }
  }
  function keepMine(m) {
    try { if (Object.keys(m).length) localStorage.setItem(MINE, JSON.stringify(m)); else localStorage.removeItem(MINE); } catch (e) {}
  }
  // The theme id for one person: a choice made on this TV, else the bridge's saved one, else the
  // house default. "" is a choice too: no theme.
  function pickOf(who) {
    var k = who || EVERYONE, m = mine(), s = source(), people = s.people && typeof s.people === "object" ? s.people : {};
    var v = typeof m[k] === "string" ? m[k] : typeof people[k] === "string" ? people[k] : typeof s["default"] === "string" ? s["default"] : "";
    return byId(v) ? v : "";
  }

  // ---------------- putting a theme on the page ----------------
  // What a theme changes that the page only reads when it starts: its home settings and its look.
  // Two themes with the same answer here (and "no theme" with a theme that sets neither) swap at once.
  function sig(th) {
    return JSON.stringify([th && th.look ? th.look : baseLook, HOME_KEYS.map(function (k) { return th && th.home[k] !== undefined ? th.home[k] : null; })]);
  }
  function cssUrl(u) { return 'url("' + u.replace(/["\\\n]/g, "") + '")'; }
  // The theme's own icons, as rules for the Night dock and More apps (their tiles carry data-pkg).
  function iconRules(th) {
    var out = [], sel = "html.th-" + th.id + " #grid .tile[data-pkg=\"";
    Object.keys(th.icons).forEach(function (p) {
      out.push(sel + p + "\"] .face > img:not(.glyph) { content: " + cssUrl(th.dir + th.icons[p]) + "; }");
    });
    Object.keys(th.tiles).forEach(function (k) {
      TILES[k].forEach(function (p) {
        out.push(sel + p + "\"] .face.tool > * { visibility: hidden; }");
        out.push(sel + p + "\"] .face.tool { background-image: " + cssUrl(th.dir + th.tiles[k]) + "; background-size: contain; background-position: center; background-repeat: no-repeat; }");
      });
    });
    return out.join("\n");
  }
  function el(id) { return D.getElementById(id); }
  function setClasses(th) {
    var root = D.documentElement, had = [];
    for (var i = 0; i < root.classList.length; i++) if (/^th-/.test(root.classList[i])) had.push(root.classList[i]);
    had.forEach(function (c) { root.classList.remove(c); });
    root.classList.toggle("themed", !!th);
    if (th) root.classList.add("th-" + th.id);
  }
  // done(): called once the theme's stylesheet is in (or could not be had), so nothing shows half dressed
  function put(id, done) {
    var th = byId(id), old = el("couch-theme-css"), gen = el("couch-theme-gen");
    cur = th ? th.id : "";
    function swap(link) {
      if (old && old !== link && old.parentNode) old.parentNode.removeChild(old);
      if (link) link.id = "couch-theme-css";
      if (!gen) { gen = D.createElement("style"); gen.id = "couch-theme-gen"; D.head.insertBefore(gen, link || null); }
      gen.textContent = th ? iconRules(th) : "";
      if (link && gen.nextSibling !== link) D.head.insertBefore(gen, link);   // the theme's own rules come after, so they win
      setClasses(th);
      if (done) done();
    }
    if (!th) { swap(null); return; }
    var link = D.createElement("link"), finished = false;
    function fin() { if (finished) return; finished = true; if (cur === th.id) swap(link); else if (link.parentNode) link.parentNode.removeChild(link); }
    link.rel = "stylesheet";
    link.href = th.dir + th.css;
    link.onload = fin; link.onerror = fin;
    setTimeout(fin, 1500);   // a stylesheet that never answers does not hold the home back
    D.head.appendChild(link);
  }

  // readConfig() in app.js: the theme's home settings go under config.json's, as a design's do.
  // Home settings made on the TV still win over them, key by key.
  function home(HOME, cfg, who) {
    var people = cfg && Array.isArray(cfg.people) ? cfg.people : [];
    var known = people.some(function (p) { return p && p.id === who; });
    var th = byId(pickOf(known ? who : people.length ? people[0].id : EVERYONE));
    booted = th;
    // the page is kept out of sight until the stylesheet is in: no flash of the plain home first
    if (th) {
      D.documentElement.classList.add("th-wait");
      put(th.id, function () { D.documentElement.classList.remove("th-wait"); });
    } else put("");
    return th ? Object.assign({}, HOME, th.home) : HOME;
  }
  // readConfig() in app.js: a theme drawn for one look shows in that look
  function look(theme) {
    baseLook = theme;
    return booted && booted.look ? booted.look : theme;
  }

  // The theme for whoever is on the couch now. One that needs other home settings than the page
  // started with starts the page again, as changing the look does (app.js restart()).
  function follow() {
    if (!H) return;
    var who = H.who() || EVERYONE, id = pickOf(H.people().length ? who : EVERYONE), th = byId(id);
    if (id === cur) return;
    if (sig(th) !== sig(booted)) { cur = id; restart(H.people().length ? who : ""); return; }
    put(id, function () { H.redraw(); });
  }
  // Start the page again, once the bridge has what this TV just told it: the choice of theme
  // (send()) and who is on the couch (app.js pickWho). A request cut off by the restart would be
  // lost, and the bridge would hand the old person back to the new page.
  function restart(who) {
    if (restarting) return;
    restarting = true;
    var done = false, tries = 0;
    function go() { if (done) return; done = true; H.restart(); }
    function heard() {
      if (!who) { go(); return; }
      try {
        H.api("GET", "/api/who").then(function (j) {
          if (!j || !j.who || j.who === who || ++tries >= 8) go();
          else setTimeout(heard, 250);
        }, go);
      } catch (e) { go(); }
    }
    setTimeout(go, 4000);   // whatever happens, the page does start again
    if (sending) sending.then(heard, heard); else heard();
  }
  function tick() {
    if (!H || restarting) return;
    var w = H.who();
    if (w === lastWho) return;
    lastWho = w;
    follow();
    if (open) draw();
  }

  // ---------------- telling the bridge ----------------
  // A choice is kept here until the bridge has it, and sent again the next time the home starts.
  function send(who) {
    var m = mine();
    if (!H || typeof m[who] !== "string") return;
    var theme = m[who];
    sending = H.api("POST", "/api/themes", { person: who, theme: theme }).then(function (j) {
      var saved = j && j.themes && j.themes.people;
      if (!saved || saved[who] !== theme) return;   // not the bridge's own answer (a preview): the choice stays on this TV
      if (W.COUCH_CONFIG && !W.COUCH_THEMES) { W.COUCH_CONFIG.themes = j.themes; listed = null; }
      var now = mine();
      if (now[who] === theme) { delete now[who]; keepMine(now); }
    }).catch(function () {});
  }
  function settle() {
    var m = mine(), s = source(), people = s.people && typeof s.people === "object" ? s.people : {}, changed = false;
    Object.keys(m).forEach(function (k) {
      if (people[k] === m[k]) { delete m[k]; changed = true; }   // the bridge has it
    });
    if (changed) keepMine(m);
    Object.keys(m).forEach(send);
  }

  // ---------------- the picker ----------------
  var WORDS = { quick_theme: "Theme", th_title: "Theme for {name}", th_title_all: "Theme", th_none: "No theme",
    th_none_sub: "The home as Couch TV draws it", th_hint: "OK to choose. Back to close.", th_on: "On now" };
  function t(key, vars) {
    var s = W.I18N ? W.I18N.t(key, vars) : key;
    if (s !== key) return s;
    s = WORDS[key] || key;
    return vars ? s.replace(/\{(\w+)\}/g, function (m, k) { return vars[k] != null ? vars[k] : m; }) : s;
  }
  var ICON = '<svg viewBox="0 0 24 24"><path d="M12 3.5a8.5 8.5 0 1 0 0 17c1.2 0 1.9-.9 1.9-1.9 0-.5-.2-.9-.5-1.3-.3-.3-.5-.7-.5-1.2 0-1 .8-1.8 1.8-1.8h2.1a3.7 3.7 0 0 0 3.7-3.7c0-3.9-3.8-7.1-8.5-7.1z"/><circle cx="7.6" cy="12" r="1" class="fill"/><circle cx="9.8" cy="8" r="1" class="fill"/><circle cx="14.2" cy="7.6" r="1" class="fill"/><circle cx="17" cy="10.8" r="1" class="fill"/></svg>';
  function esc(s) { return H && H.esc ? H.esc(s) : String(s).replace(/[&<>"']/g, function (c) { return "&#" + c.charCodeAt(0) + ";"; }); }
  // the Theme quick button: the palette, and the theme's name beside it where the look shows names
  function button(e) {
    var th = byId(cur);
    return ICON + "<span>" + (e || esc)(th ? th.name : t("quick_theme")) + "</span>";
  }
  function any() { return list().length > 0; }

  var STYLE = [
    "html.th-wait body { visibility: hidden; }",
    "#theme-pick { position: fixed; left: 0; top: 0; right: 0; bottom: 0; z-index: 2147483000; display: none; background: rgba(8, 9, 12, 0.82); color: #fff; font-family: Inter, system-ui, sans-serif; }",
    "#theme-pick.on { display: block; }",
    "#theme-pick .thp-title { position: absolute; left: 6rem; top: 4.5rem; font-size: 2.75rem; font-weight: 600; letter-spacing: -0.01em; }",
    "#theme-pick .thp-hint { position: absolute; left: 6rem; bottom: 3.5rem; font-size: 1.375rem; color: rgba(255, 255, 255, 0.6); }",
    "#theme-pick .thp-list { position: absolute; left: 0; right: 0; top: 10rem; bottom: 7.5rem; overflow: hidden; }",
    "#theme-pick .thp-grid { display: grid; grid-template-columns: repeat(4, 25rem); gap: 2rem 2.6667rem; padding: 1.5rem 6rem; }",
    "#theme-pick .thp-card { position: relative; border-radius: 1.25rem; background: #1f222a; overflow: hidden; outline: 0.25rem solid transparent; outline-offset: 0.25rem; transition: transform 0.12s ease-out; }",
    "#theme-pick .thp-card.thp-focus { outline-color: #fff; transform: scale(1.04); background: #2c303b; }",
    "#theme-pick .thp-pic { height: 14.0625rem; background: #14161b center / cover no-repeat; display: flex; align-items: center; justify-content: center; font-size: 4rem; font-weight: 600; color: rgba(255, 255, 255, 0.28); }",
    "#theme-pick .thp-name { padding: 0.875rem 1.25rem 1rem; font-size: 1.625rem; font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }",
    "#theme-pick .thp-sub { display: block; margin-top: 0.125rem; font-size: 1.125rem; font-weight: 400; color: rgba(255, 255, 255, 0.6); }",
    "#theme-pick .thp-on { position: absolute; right: 0.875rem; top: 0.875rem; padding: 0.25rem 0.875rem; border-radius: 1rem; background: #fff; color: #111; font-size: 1.125rem; font-weight: 600; }"
  ].join("\n");
  function style() {
    if (el("couch-theme-base")) return;
    var s = D.createElement("style");
    s.id = "couch-theme-base";
    s.textContent = STYLE;
    D.head.insertBefore(s, D.head.firstChild);
  }
  function whoNow() { return H && H.people().length ? H.who() || EVERYONE : EVERYONE; }
  // Built with nodes and textContent, never markup: a theme's name is somebody else's words
  function node(cls, text) {
    var n = D.createElement("div");
    n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function draw() {
    var box = el("theme-pick");
    if (!box) {
      box = D.createElement("div");
      box.id = "theme-pick";
      box.setAttribute("role", "dialog");
      D.body.appendChild(box);
      box.addEventListener("click", function (e) {
        var c = e.target && e.target.closest ? e.target.closest(".thp-card") : null;
        if (!c) { shut(); return; }
        at = Math.max(0, cards.indexOf(c.getAttribute("data-id")));
        choose();
      });
    }
    var who = whoNow(), person = H.people().filter(function (p) { return p.id === who; })[0], on = pickOf(who);
    cards = [""].concat(list().map(function (th) { return th.id; }));
    at = Math.max(0, Math.min(at, cards.length - 1));
    box.setAttribute("aria-label", t("quick_theme"));
    while (box.firstChild) box.removeChild(box.firstChild);
    box.appendChild(node("thp-title", person ? t("th_title", { name: person.name }) : t("th_title_all")));
    var listEl = node("thp-list"), grid = node("thp-grid");
    cards.forEach(function (id) {
      var th = byId(id), card = node("thp-card"), pic = node("thp-pic"), name = node("thp-name", th ? th.name : t("th_none"));
      card.setAttribute("data-id", id);
      card.setAttribute("role", "option");
      if (th && th.preview) pic.style.backgroundImage = cssUrl(th.dir + th.preview);
      else if (th) pic.textContent = th.name.charAt(0).toUpperCase();
      if (!th) { var sub = D.createElement("span"); sub.className = "thp-sub"; sub.textContent = t("th_none_sub"); name.appendChild(sub); }
      card.appendChild(pic);
      card.appendChild(name);
      if (id === on) { var badge = D.createElement("span"); badge.className = "thp-on"; badge.textContent = t("th_on"); card.appendChild(badge); }
      grid.appendChild(card);
    });
    listEl.appendChild(grid);
    box.appendChild(listEl);
    box.appendChild(node("thp-hint", t("th_hint")));
    box.classList.add("on");
    show();
  }
  // the focused card, kept in sight when the list is longer than the screen
  function show() {
    var box = el("theme-pick"), all = box ? box.querySelectorAll(".thp-card") : [];
    for (var i = 0; i < all.length; i++) {
      all[i].classList.toggle("thp-focus", i === at);
      all[i].setAttribute("aria-selected", i === at ? "true" : "false");
    }
    var c = all[at], listEl = box && box.querySelector(".thp-list");
    if (!c || !listEl) return;
    var top = c.offsetTop - 24, bottom = c.offsetTop + c.offsetHeight + 24;
    if (top < listEl.scrollTop) listEl.scrollTop = top;
    else if (bottom > listEl.scrollTop + listEl.clientHeight) listEl.scrollTop = bottom - listEl.clientHeight;
  }
  function wake() {
    clearTimeout(idleTimer);
    idleTimer = setTimeout(shut, IDLE_MS);
  }
  function openPicker() {
    if (!H || !any() || open) return;
    open = true;
    at = Math.max(0, [""].concat(list().map(function (th) { return th.id; })).indexOf(pickOf(whoNow())));
    style();
    draw();
    wake();
  }
  function shut() {
    if (!open) return;
    open = false;
    clearTimeout(idleTimer);
    var box = el("theme-pick");
    if (box) { box.classList.remove("on"); while (box.firstChild) box.removeChild(box.firstChild); }
  }
  function choose() {
    var id = cards[at] || "", who = whoNow(), m = mine();
    m[who] = id;
    keepMine(m);
    shut();
    send(who);
    follow();
    if (H) H.redraw();
  }

  // The remote. While the picker is open its keys stop here (the capture phase, before app.js);
  // a key that went down before it opened is left to app.js, so its own count of held keys stays right.
  var ARROW = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0], Up: [0, -1], Down: [0, 1], Left: [-1, 0], Right: [1, 0] };
  var ARROW_CODE = { 38: [0, -1], 40: [0, 1], 37: [-1, 0], 39: [1, 0], 19: [0, -1], 20: [0, 1], 21: [-1, 0], 22: [1, 0] };
  function arrowOf(e) { return ARROW[e.key] || (e.key === "Unidentified" || !e.key ? ARROW_CODE[e.keyCode] : null) || null; }
  function isOk(e) { return ["Enter", " ", "Select", "Accept", "NumpadEnter"].indexOf(e.key) >= 0 || e.keyCode === 13 || e.keyCode === 23 || e.keyCode === 32; }
  function isBack(e) { return ["Escape", "Esc", "Backspace", "GoBack", "BrowserBack"].indexOf(e.key) >= 0 || [27, 8, 10009, 461].indexOf(e.keyCode) >= 0; }
  function keyId(e) { return (e.key && e.key !== "Unidentified" ? e.key : "") + ":" + (e.keyCode || 0); }
  function stop(e) { e.preventDefault(); e.stopImmediatePropagation(); }
  W.addEventListener("keydown", function (e) {
    if (!open) { setTimeout(tick, 0); return; }
    var a = arrowOf(e), ok = isOk(e), back = isBack(e);
    if (!a && !ok && !back) return;
    stop(e);
    downs[keyId(e)] = true;
    wake();
    if (a) {
      var n = at + a[0] + a[1] * 4;
      if (a[0] && Math.floor(n / 4) !== Math.floor(at / 4)) n = at;   // the ends of a row stay put
      if (n >= 0 && n < cards.length) { at = n; show(); }
    } else if (ok) { if (!e.repeat) choose(); }
    else shut();
  }, true);
  W.addEventListener("keyup", function (e) {
    var k = keyId(e);
    if (downs[k]) { delete downs[k]; stop(e); }
    setTimeout(tick, 0);
  }, true);

  function init(hooks) {
    H = hooks;
    var S = W.I18N && W.I18N.strings && W.I18N.strings.en;
    if (S) Object.keys(WORDS).forEach(function (k) { if (S[k] == null) S[k] = WORDS[k]; });
    style();
    lastWho = H.who();
    settle();
    follow();
    setInterval(tick, 1000);   // a person picked from the phone or another TV (app.js followWho)
  }

  style();
  W.CouchThemes = { init: init, home: home, look: look, any: any, button: button, open: openPicker, close: shut,
    // for tests and previews
    list: list, current: function () { return cur; }, pickOf: pickOf, isOpen: function () { return open; }, clean: clean };
})();
