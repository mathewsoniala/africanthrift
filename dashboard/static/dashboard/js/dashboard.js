(function () {
  "use strict";

  /* ---------- Theme switch ---------- */
  var root = document.documentElement;
  var toggle = document.getElementById("theme-toggle");
  function syncToggle() {
    if (toggle) toggle.setAttribute("aria-checked", String(root.dataset.theme === "dark"));
  }
  if (toggle) {
    syncToggle();
    toggle.addEventListener("click", function () {
      var next = root.dataset.theme === "dark" ? "light" : "dark";
      root.dataset.theme = next;
      try { localStorage.setItem("dash-theme", next); } catch (e) {}
      syncToggle();
    });
  }

  /* ---------- Mobile menu ---------- */
  var menuBtn = document.getElementById("menu-btn");
  function setNav(open) {
    document.body.classList.toggle("nav-open", open);
    if (menuBtn) menuBtn.setAttribute("aria-expanded", String(open));
  }
  if (menuBtn) menuBtn.addEventListener("click", function () { setNav(!document.body.classList.contains("nav-open")); });
  document.querySelectorAll("[data-nav-close]").forEach(function (el) { el.addEventListener("click", function () { setNav(false); }); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") setNav(false); });

  /* ---------- Revenue chart ---------- */
  var host = document.getElementById("revenue-chart");
  var dataEl = document.getElementById("revenue-data");
  if (!host || !dataEl) return;

  var d = JSON.parse(dataEl.textContent);
  var emptyMsg = document.getElementById("revenue-empty");

  function compact(n) {
    if (n >= 1e6) return (Math.round(n / 1e5) / 10) + "M";
    if (n >= 1e3) return (Math.round(n / 100) / 10) + "k";
    return String(Math.round(n));
  }
  function niceMax(v) {
    if (v <= 0) return 1000;
    var p = Math.pow(10, Math.floor(Math.log10(v))), n = v / p;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
  }
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }

  var W = 640, H = 250, pl = 44, pr = 16, pt = 30, pb = 30;
  var pw = W - pl - pr, ph = H - pt - pb;
  var n = d.values.length;
  var max = niceMax(Math.max.apply(null, d.values));
  var xs = d.values.map(function (_, i) { return pl + (n === 1 ? pw / 2 : i * pw / (n - 1)); });
  var ys = d.values.map(function (v) { return pt + ph - (v / max) * ph; });

  // Smooth curve (Catmull-Rom to Bezier), control points kept inside the plot
  function path() {
    var out = "M" + xs[0] + "," + ys[0];
    for (var i = 0; i < n - 1; i++) {
      var p0 = i ? i - 1 : i, p3 = i + 2 < n ? i + 2 : i + 1, t = 0.18;
      var c1x = xs[i] + (xs[i + 1] - xs[p0]) * t, c2x = xs[i + 1] - (xs[p3] - xs[i]) * t;
      var c1y = Math.min(pt + ph, Math.max(pt, ys[i] + (ys[i + 1] - ys[p0]) * t));
      var c2y = Math.min(pt + ph, Math.max(pt, ys[i + 1] - (ys[p3] - ys[i]) * t));
      out += " C" + c1x + "," + c1y + " " + c2x + "," + c2y + " " + xs[i + 1] + "," + ys[i + 1];
    }
    return out;
  }

  var svg = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Revenue for the last ' + n + ' months">';
  for (var g = 0; g <= 4; g++) {
    var gy = pt + ph - (g / 4) * ph;
    svg += '<line class="grid-line" x1="' + pl + '" x2="' + (W - pr) + '" y1="' + gy + '" y2="' + gy + '"/>';
    svg += '<text class="axis" x="' + (pl - 8) + '" y="' + (gy + 4) + '" text-anchor="end">' + compact(max * g / 4) + "</text>";
  }
  d.labels.forEach(function (l, i) {
    svg += '<text class="axis" x="' + xs[i] + '" y="' + (H - 6) + '" text-anchor="middle">' + esc(l) + "</text>";
  });

  if (d.peak !== null) {
    var p = path();
    svg += '<path class="area" d="' + p + " L" + xs[n - 1] + "," + (pt + ph) + " L" + xs[0] + "," + (pt + ph) + ' Z"/>';
    svg += '<path class="line" d="' + p + '"/>';
    var px = xs[d.peak], py = ys[d.peak], label = "Best month";
    svg += '<g class="tag"><rect x="' + (px - 36) + '" y="' + (py - 30) + '" width="72" height="18" rx="9"/>' +
           '<text x="' + px + '" y="' + (py - 17.5) + '" text-anchor="middle">' + label + "</text></g>";
    svg += '<circle class="dot" cx="' + px + '" cy="' + py + '" r="5"/>';
    svg += '<line class="cursor" id="cursor" y1="' + pt + '" y2="' + (pt + ph) + '"/>';
    svg += '<circle class="dot" id="hover-dot" r="5" style="opacity:0"/>';
    svg += '<rect id="hit" x="' + pl + '" y="' + pt + '" width="' + pw + '" height="' + ph + '" fill="transparent"/>';
  }
  svg += "</svg>";
  host.innerHTML = svg + '<div class="tip" id="tip"></div>';

  if (d.peak === null) {
    if (emptyMsg) emptyMsg.hidden = false;
    return;
  }

  // Hover: show the value for the nearest month
  var hit = document.getElementById("hit"), tip = document.getElementById("tip");
  var cursor = document.getElementById("cursor"), hdot = document.getElementById("hover-dot");
  var box = host.querySelector("svg");
  function show(evt) {
    var r = box.getBoundingClientRect(), scale = W / r.width;
    var x = (evt.clientX - r.left) * scale, best = 0;
    xs.forEach(function (v, i) { if (Math.abs(v - x) < Math.abs(xs[best] - x)) best = i; });
    cursor.setAttribute("x1", xs[best]); cursor.setAttribute("x2", xs[best]); cursor.style.opacity = 1;
    hdot.setAttribute("cx", xs[best]); hdot.setAttribute("cy", ys[best]); hdot.style.opacity = 1;
    tip.textContent = d.labels[best] + ": KES " + Math.round(d.values[best]).toLocaleString();
    tip.style.left = (xs[best] / scale) + "px";
    tip.style.top = (ys[best] / scale) + "px";
    tip.style.opacity = 1;
  }
  function hide() { cursor.style.opacity = 0; hdot.style.opacity = 0; tip.style.opacity = 0; }
  hit.addEventListener("pointermove", show);
  hit.addEventListener("pointerdown", show);
  hit.addEventListener("pointerleave", hide);
})();
