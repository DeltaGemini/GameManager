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
