// Small progressive enhancements. Every page works without JavaScript.
(function () {
  document.querySelectorAll("select[data-autosubmit]").forEach(function (el) {
    el.addEventListener("change", function () { el.form.submit(); });
  });

  // ------------------------------------------------------------ themes
  // The header's Theme menu and Settings' Appearance buttons, both from
  // static/theme.js (window.GMTheme), as RetroManager's ThemeMenu does.
  var T = window.GMTheme;
  function swatch(t) {
    var sw = document.createElement("span");
    sw.className = "rm-swatch"; sw.setAttribute("aria-hidden", "true");
    t.swatch.forEach(function (c) { var s = document.createElement("span"); s.style.background = c; sw.appendChild(s); });
    return sw;
  }
  function themeButton(t, role) {
    var b = document.createElement("button");
    b.type = "button"; b.dataset.theme = t.key; b.setAttribute("role", role);
    var label = document.createElement("span"); label.textContent = t.label;
    b.appendChild(swatch(t)); b.appendChild(label);
    if (role === "menuitemradio") {
      var check = document.createElement("span");
      check.className = "rm-check"; check.setAttribute("aria-hidden", "true"); check.textContent = "✓";
      b.appendChild(check);
    }
    b.addEventListener("click", function () { T.set(t.key); });
    return b;
  }
  function markCurrent() {
    var key = T.current().key;
    document.querySelectorAll("button[data-theme]").forEach(function (b) {
      var on = b.dataset.theme === key;
      b.setAttribute("aria-checked", on ? "true" : "false");
      b.classList.toggle("on", on);
      var check = b.querySelector(".rm-check");
      if (check) check.style.visibility = on ? "visible" : "hidden";
    });
  }
  if (T) {
    document.querySelectorAll("[data-theme-menu]").forEach(function (wrap) {
      var btn = wrap.querySelector("button"), menu = wrap.querySelector("[role=menu]");
      T.THEMES.forEach(function (t) { menu.appendChild(themeButton(t, "menuitemradio")); });
      btn.hidden = false;
      function items() { return Array.prototype.slice.call(menu.querySelectorAll("button")); }
      function open(show) {
        menu.hidden = !show; btn.setAttribute("aria-expanded", show ? "true" : "false");
        if (show) { var cur = menu.querySelector("[aria-checked=true]") || items()[0]; cur.focus(); }
      }
      btn.addEventListener("click", function () { open(menu.hidden); });
      menu.addEventListener("click", function (e) { if (e.target.closest("button")) { open(false); btn.focus(); } });
      menu.addEventListener("keydown", function (e) {
        var list = items(), i = list.indexOf(document.activeElement);
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          e.preventDefault();
          list[(i + (e.key === "ArrowDown" ? 1 : list.length - 1)) % list.length].focus();
        } else if (e.key === "Home" || e.key === "End") {
          e.preventDefault(); list[e.key === "Home" ? 0 : list.length - 1].focus();
        } else if (e.key === "Escape" || e.key === "Tab") {
          open(false); if (e.key === "Escape") btn.focus();
        }
      });
      document.addEventListener("mousedown", function (e) { if (!menu.hidden && !wrap.contains(e.target)) open(false); });
    });
    document.querySelectorAll("[data-theme-picker]").forEach(function (box) {
      T.THEMES.forEach(function (t) { box.appendChild(themeButton(t, "radio")); });
    });
    markCurrent();
    window.addEventListener("gamemanager:theme", markCurrent);
    // Another tab chose a theme: follow it
    window.addEventListener("storage", function (e) { if (e.key === T.STORE) T.set(T.current().key); });
  }

  // Settings > Appearance: Screen size (static/theme.js, window.GMScreen)
  var S = window.GMScreen;
  if (S) {
    document.querySelectorAll("[data-screen-picker]").forEach(function (box) {
      S.SCREENS.forEach(function (sc) {
        var b = document.createElement("button");
        b.type = "button"; b.dataset.screen = sc.key; b.setAttribute("role", "radio");
        var text = document.createElement("span"); text.className = "stack";
        var label = document.createElement("span"); label.textContent = sc.label;
        var hint = document.createElement("span"); hint.className = "tiny muted"; hint.textContent = sc.hint;
        text.appendChild(label); text.appendChild(hint); b.appendChild(text);
        b.addEventListener("click", function () { S.set(sc.key); });
        box.appendChild(b);
      });
    });
    var markScreen = function () {
      var key = S.current().key;
      document.querySelectorAll("button[data-screen]").forEach(function (b) {
        var on = b.dataset.screen === key;
        b.setAttribute("aria-checked", on ? "true" : "false");
        b.classList.toggle("on", on);
      });
    };
    markScreen();
    window.addEventListener("gamemanager:screen", markScreen);
    window.addEventListener("storage", function (e) { if (e.key === S.STORE) S.set(S.current().key); });
  }

  // Arrow keys (a TV remote's too) move between the rows of a list or the
  // tiles of the cover grid, so nobody has to Tab through every link.
  document.addEventListener("keydown", function (e) {
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    var keys = { ArrowDown: 1, ArrowUp: -1, ArrowRight: 1, ArrowLeft: -1 };
    if (!(e.key in keys)) return;
    var item = document.activeElement && document.activeElement.closest &&
      document.activeElement.closest(".system-item, .game-item, .cover-tile");
    if (!item) return;
    var list = item.parentElement, horizontal = e.key === "ArrowLeft" || e.key === "ArrowRight";
    var siblings = Array.prototype.filter.call(list.children, function (n) { return n.matches("a"); });
    var i = siblings.indexOf(item), step = keys[e.key];
    var style = getComputedStyle(list), grid = style.display === "grid";
    if (grid && !horizontal) {
      // One row up or down: as many items as fit across
      var top = item.offsetTop, across = siblings.filter(function (n) { return n.offsetTop === top; }).length || 1;
      step *= across;
    } else if (!grid && horizontal !== (style.flexDirection === "row")) {
      return; // across a single column, or along a single row, the keys keep their usual job
    }
    var next = siblings[i + step];
    if (!next) return;
    e.preventDefault();
    next.focus();
    if (next.scrollIntoView) next.scrollIntoView({ block: "nearest", inline: "nearest" });
  });

  // ------------------------------------------------------ keyboard keys
  // As in RetroManager: / to search, Esc to close the chosen game
  document.addEventListener("keydown", function (e) {
    var t = e.target, typing = t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
    if (e.key === "/" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey) {
      var box = document.querySelector("[data-search-key]");
      if (box) { e.preventDefault(); box.focus(); box.select(); }
    } else if (e.key === "Escape" && !typing && !document.querySelector(".rm-menu:not([hidden])")) {
      var app = document.querySelector(".app-container[data-close-href]");
      if (app) window.location.href = app.dataset.closeHref;
    }
  });
  // Keep the chosen game in view in its list
  var chosen = document.querySelector(".game-item.active, .cover-tile.active");
  if (chosen && chosen.scrollIntoView) chosen.scrollIntoView({ block: "nearest" });

  var input = document.getElementById("check-input");
  var out = document.getElementById("check-results");
  if (!input || !out) return;

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text) n.textContent = text;
    return n;
  }
  function hitCard(kind, href, icon, head, detail) {
    var card = el(href ? "a" : "div", "hit " + kind);
    if (href) card.href = href;
    var i = el("span", "hit-icon", icon); i.setAttribute("aria-hidden", "true");
    var s = el("span", "stack");
    s.appendChild(el("span", "hit-head", head));
    s.appendChild(el("span", "hit-detail", detail));
    card.appendChild(i); card.appendChild(s);
    return card;
  }
  function render(data) {
    out.replaceChildren();
    data.hits.forEach(function (h) {
      out.appendChild(h.owned
        ? hitCard("yes", "/game/" + h.id, "✓", "Yes, you own " + h.title,
            "On " + h.sources.join(", ") + (h.copies > 1 ? ". You have " + h.copies + " copies." : "."))
        : hitCard("wish", "/game/" + h.id, "★", "Not owned yet: " + h.title,
            "It is on your " + h.sources.join(", ") + " wishlist."));
    });
    if (data.none) {
      out.appendChild(hitCard("no", null, "✕", "Not in your collection",
        "Nothing in any store, console or RetroManager matches “" + data.query + "”."));
      if (data.suggest.length) {
        out.appendChild(el("p", "muted", "Did you mean"));
        var row = el("div", "chiprow");
        data.suggest.forEach(function (s) {
          var a = el("a", "chip", s.title); a.href = "/game/" + s.id; row.appendChild(a);
        });
        out.appendChild(row);
      }
    }
  }
  // The "Prices in the stores" box under the results: a button for whatever
  // is typed, pressed by itself when nothing in the library matches.
  var pbox = document.getElementById("check-prices"), ptimer = null;
  function updatePrices(data) {
    if (!pbox) return;
    var q = (data.query || "").trim();
    pbox.hidden = q.length < 2;
    clearTimeout(ptimer);
    if (q.length < 2) return;
    var enc = encodeURIComponent(q);
    var a = el("a", "btn btn-secondary btn-small", "Check prices for “" + q + "”");
    a.href = "/check?q=" + enc + "&prices=1";
    a.dataset.pricesLoad = "/prices?q=" + enc;
    pbox.querySelector("[data-prices-slot]").replaceChildren(a);
    if (data.none && q.length >= 3 && window.GMPrices) {
      ptimer = setTimeout(function () {
        if (input.value.trim() === q) window.GMPrices.load(pbox, a.dataset.pricesLoad);
      }, 700);
    }
  }
  var timer = null, seq = 0;
  input.addEventListener("input", function () {
    clearTimeout(timer);
    timer = setTimeout(function () {
      var mine = ++seq;
      fetch("/api/check?q=" + encodeURIComponent(input.value))
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (mine !== seq) return;
          render(data);
          updatePrices(data);
          history.replaceState(null, "", "/check?q=" + encodeURIComponent(input.value));
        })
        .catch(function () {});
    }, 150);
  });
})();

// Settings on a phone: with no section chosen only the list shows, so none of
// it should look chosen (a wide screen shows Appearance beside the list).
(function () {
  var nav = document.querySelector(".settings:not(.picked) .settings-nav");
  if (!nav || !window.matchMedia("(max-width: 760px)").matches) return;
  nav.querySelectorAll(".active").forEach(function (a) {
    a.classList.remove("active");
    a.removeAttribute("aria-current");
  });
})();

// Settings › General: a search box over the time zone list. The list itself
// is a plain <select>, so phones show their own picker; typing narrows it.
(function () {
  var sel = document.getElementById("gm-tz");
  var box = document.getElementById("gm-tz-filter");
  if (!sel || !box) return;
  var groups = Array.prototype.map.call(sel.querySelectorAll("optgroup"), function (g) {
    return { label: g.label, options: Array.prototype.slice.call(g.querySelectorAll("option")) };
  });
  var first = sel.options[0];
  function norm(t) { return t.toLowerCase().replace(/[_/()]+/g, " ").replace(/\s+/g, " ").trim(); }
  function apply() {
    var words = norm(box.value).split(" ").filter(Boolean);
    var chosen = sel.value;
    while (sel.firstChild) sel.removeChild(sel.firstChild);
    sel.appendChild(first);
    var shown = 0, firstMatch = null;
    groups.forEach(function (g) {
      var keep = g.options.filter(function (o) {
        if (o.value === chosen) return true;
        var hay = norm(g.label + " " + o.value + " " + o.textContent);
        return words.every(function (w) { return hay.indexOf(w) >= 0; });
      });
      if (!keep.length) return;
      var og = document.createElement("optgroup");
      og.label = g.label;
      keep.forEach(function (o) {
        og.appendChild(o);
        if (o.value !== chosen) { shown++; if (!firstMatch) firstMatch = o; }
      });
      sel.appendChild(og);
    });
    sel.value = chosen;
    if (words.length && shown === 1 && firstMatch) sel.value = firstMatch.value;
  }
  box.hidden = false;
  box.addEventListener("input", apply);
  box.addEventListener("keydown", function (e) {
    if (e.key === "Enter") { e.preventDefault(); sel.focus(); }
  });
})();

// Store prices: "Check prices" and "Check again" fetch just the prices and put
// them in place. Without JavaScript the same links load the whole page.
(function () {
  function load(box, src) {
    var slot = box.querySelector("[data-prices-slot]") || box;
    var mine = (box._pricesSeq = (box._pricesSeq || 0) + 1);
    var note = document.createElement("p");
    note.className = "muted small";
    note.textContent = "Asking the stores…";
    slot.replaceChildren(note);
    slot.setAttribute("aria-busy", "true");
    fetch(src, { headers: { Accept: "text/html" } })
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.text(); })
      .then(function (html) {
        if (mine !== box._pricesSeq) return;
        // Drawn by GameManager's own template, with every value escaped.
        slot.innerHTML = html;
        slot.removeAttribute("aria-busy");
      })
      .catch(function () {
        if (mine !== box._pricesSeq) return;
        note.textContent = "Couldn't get prices just now. Try again in a moment.";
        slot.removeAttribute("aria-busy");
      });
  }
  window.GMPrices = { load: load };
  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest("[data-prices-load]");
    var box = a && a.closest("[data-prices-box]");
    if (!box) return;
    e.preventDefault();
    load(box, a.dataset.pricesLoad);
  });
  var auto = document.querySelector("[data-prices-box][data-auto]");
  var first = auto && auto.querySelector("[data-prices-load]");
  if (first) load(auto, first.dataset.pricesLoad);
})();

// Library columns: drag the line between two columns (or focus it and use the
// arrow keys) to make one wider; double-click it, or press Enter, to go back
// to the usual width. "Hide sources" gives the games the Sources column's
// room. All remembered in this browser (window.GMColumns, static/theme.js).
// Phones show one column at a time, and a TV is used with a remote, so
// neither gets handles; a TV can still hide Sources.
(function () {
  var C = window.GMColumns;
  if (!C) return;

  // Settings > Appearance
  document.querySelectorAll("[data-columns-sources]").forEach(function (b) {
    function mark() {
      var hidden = C.current().hideSources;
      b.textContent = hidden ? "Show" : "Hide";
      b.setAttribute("aria-pressed", hidden ? "false" : "true");
    }
    b.hidden = false; mark();
    b.addEventListener("click", function () { C.set({ hideSources: !C.current().hideSources }); });
    window.addEventListener("gamemanager:columns", mark);
  });
  document.querySelectorAll("[data-columns-reset]").forEach(function (b) {
    var note = document.querySelector("[data-columns-note]");
    b.hidden = false;
    b.addEventListener("click", function () {
      C.reset();
      if (note) note.textContent = "Columns are back to their usual widths.";
    });
  });
  window.addEventListener("storage", function (e) { if (e.key === C.STORE) C.set({}, false); });

  var app = document.querySelector(".app-container");
  if (!app) return;
  var sidebar = app.querySelector(".sidebar"), list = app.querySelector(".game-list"), detail = app.querySelector(".detail-panel");
  var GAMES_MIN = 340;

  // "Hide sources" / "Show sources" in the Games heading
  var title = list && list.querySelector(".game-list-header-title");
  var toggle = null;
  if (title) {
    toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "btn btn-secondary btn-small col-toggle";
    toggle.setAttribute("aria-controls", "gm-sources");
    sidebar.id = sidebar.id || "gm-sources";
    toggle.addEventListener("click", function () { C.set({ hideSources: !C.current().hideSources }); });
    var sw = title.querySelector(".view-switch");
    title.insertBefore(toggle, sw);
  }

  function shown(el) { return el && getComputedStyle(el).display !== "none"; }
  function makeHandle(key, label, panel) {
    var h = document.createElement("div");
    h.className = "col-handle";
    h.tabIndex = 0;
    h.setAttribute("role", "separator");
    h.setAttribute("aria-orientation", "vertical");
    h.setAttribute("aria-label", label);
    h.title = label + " (drag; double-click for the usual width)";
    h.dataset.col = key;
    h.hidden = true;
    app.appendChild(h);
    return { el: h, key: key, panel: panel };
  }
  var handles = [
    makeHandle("sources", "Resize the Sources column", sidebar),
    makeHandle("detail", "Resize the game details column", detail),
  ];

  function maxFor(key) {
    var total = app.clientWidth;
    var other = key === "sources" ? (shown(detail) && shown(list) ? detail.offsetWidth : 0) : (C.current().hideSources ? 0 : sidebar.offsetWidth);
    return Math.max(C.LIMITS[key][0], Math.min(C.LIMITS[key][1], total - other - GAMES_MIN));
  }
  function widthFrom(handle, clientX) {
    var r = handle.panel.getBoundingClientRect();
    var w = handle.key === "sources" ? clientX - r.left : r.right - clientX;
    return Math.max(C.LIMITS[handle.key][0], Math.min(maxFor(handle.key), w));
  }

  function layout() {
    var grid = getComputedStyle(app).display === "grid";
    var tv = document.documentElement.dataset.screen === "tv";
    var hidden = C.current().hideSources;
    if (toggle) {
      toggle.hidden = !grid;
      toggle.textContent = hidden ? "Show sources" : "Hide sources";
      toggle.setAttribute("aria-expanded", hidden ? "false" : "true");
    }
    var box = app.getBoundingClientRect();
    handles.forEach(function (h) {
      var ok = grid && !tv && shown(h.panel) &&
        (h.key === "sources" ? !hidden : shown(list));
      h.el.hidden = !ok;
      if (!ok) return;
      var r = h.panel.getBoundingClientRect();
      h.el.style.left = ((h.key === "sources" ? r.right : r.left) - box.left) + "px";
      var w = Math.round(r.width);
      h.el.setAttribute("aria-valuenow", String(w));
      h.el.setAttribute("aria-valuemin", String(C.LIMITS[h.key][0]));
      h.el.setAttribute("aria-valuemax", String(Math.round(maxFor(h.key))));
      h.el.setAttribute("aria-valuetext", w + " pixels wide");
    });
  }
  var queued = false;
  function relayout() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(function () { queued = false; layout(); });
  }

  handles.forEach(function (h) {
    var el = h.el;
    function change(width, keep) { var c = {}; c[h.key] = width; C.set(c, keep); }
    el.addEventListener("pointerdown", function (e) {
      if (e.button !== 0) return;
      e.preventDefault();
      el.setPointerCapture(e.pointerId);
      el.classList.add("dragging");
      document.documentElement.classList.add("col-dragging");
      var last = null;
      function move(ev) { last = widthFrom(h, ev.clientX); change(last, false); }
      function up() {
        el.removeEventListener("pointermove", move);
        el.removeEventListener("pointerup", up);
        el.removeEventListener("pointercancel", up);
        el.classList.remove("dragging");
        document.documentElement.classList.remove("col-dragging");
        if (last !== null) change(last, true);
      }
      el.addEventListener("pointermove", move);
      el.addEventListener("pointerup", up);
      el.addEventListener("pointercancel", up);
    });
    el.addEventListener("dblclick", function () { change(null, true); });
    el.addEventListener("keydown", function (e) {
      var step = e.shiftKey ? 64 : 16, dir = 0;
      if (e.key === "ArrowLeft") dir = -1;
      else if (e.key === "ArrowRight") dir = 1;
      else if (e.key === "Enter") { e.preventDefault(); change(null, true); return; }
      else return;
      e.preventDefault();
      // The line moves the way the arrow points: the details column, on the
      // right of its line, gets wider as the line moves left
      var now = h.panel.getBoundingClientRect().width;
      var w = now + (h.key === "sources" ? dir : -dir) * step;
      change(Math.max(C.LIMITS[h.key][0], Math.min(maxFor(h.key), w)), true);
    });
  });

  window.addEventListener("gamemanager:columns", relayout);
  window.addEventListener("gamemanager:screen", relayout);
  window.addEventListener("resize", relayout);
  if (window.ResizeObserver) new ResizeObserver(relayout).observe(app);
  layout();
})();

// ------------------------------------------------------ sign-in codes
// While Settings shows a sign-in code (Xbox), ask the server every few
// seconds whether it was used, so the page finishes by itself. The Finish
// button does the same without JavaScript.
(function () {
  var box = document.querySelector("[data-device-check]");
  if (!box || !window.fetch) return;
  var url = box.getAttribute("data-device-check");
  var back = box.getAttribute("data-settings");
  var wait = Math.max(3, parseInt(box.getAttribute("data-interval"), 10) || 5) * 1000;
  var status = box.querySelector(".device-status");
  function go(msg, err) {
    var q = "&msg=" + encodeURIComponent(msg) + (err ? "&mt=err" : "");
    window.location.assign(back + q);
  }
  var timer = null, busy = false;
  function later(ms) { clearTimeout(timer); timer = setTimeout(check, ms); }
  function check() {
    if (busy) return;
    if (document.hidden) { later(wait); return; }
    busy = true;
    fetch(url, { method: "POST", headers: { Accept: "application/json" }, credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : { state: "waiting" }; })
      .then(function (res) {
        busy = false;
        if (res.state === "done") go(res.msg, false);
        else if (res.state === "error") go(res.msg, true);
        else later(wait);
      })
      .catch(function () {
        busy = false;
        if (status) status.textContent = "Can't reach GameManager just now; still trying.";
        later(wait * 2);
      });
  }
  later(wait);
  // Back from the Microsoft tab: check straight away.
  document.addEventListener("visibilitychange", function () { if (!document.hidden) later(300); });
})();
