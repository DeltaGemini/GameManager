// Small progressive enhancements. Every page works without JavaScript.
(function () {
  document.querySelectorAll("select[data-autosubmit]").forEach(function (el) {
    el.addEventListener("change", function () { el.form.submit(); });
  });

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
          history.replaceState(null, "", "/check?q=" + encodeURIComponent(input.value));
        })
        .catch(function () {});
    }, 150);
  });
})();
