(function () {
  "use strict";

  /* ---------- Living dot grid ---------- */
  var canvas = document.getElementById("grid");
  var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var surge = 0; // 0..1, raised on submit

  if (canvas && canvas.getContext) {
    var ctx = canvas.getContext("2d");
    var SPACING = 30;
    var w = 0, h = 0, dpr = 1;
    var mouse = { x: -9999, y: -9999 };
    var t0 = performance.now();

    function resize() {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      var r = canvas.getBoundingClientRect();
      w = r.width; h = r.height;
      canvas.width = w * dpr;
      canvas.height = h * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function draw(now) {
      var t = (now - t0) / 1000;
      var speed = 1.1 + surge * 3.5;
      ctx.clearRect(0, 0, w, h);

      // Ripple origin drifts slowly across the stage.
      var ox = w * (0.3 + 0.1 * Math.sin(t * 0.2));
      var oy = h * (0.35 + 0.1 * Math.cos(t * 0.17));

      var cols = Math.ceil(w / SPACING) + 1;
      var rows = Math.ceil(h / SPACING) + 1;

      for (var i = 0; i < cols; i++) {
        for (var j = 0; j < rows; j++) {
          var x = i * SPACING, y = j * SPACING;
          var d = Math.hypot(x - ox, y - oy);
          var wave = (Math.sin(d * 0.018 - t * speed) + 1) / 2;   // 0..1
          var md = Math.hypot(x - mouse.x, y - mouse.y);
          var near = Math.max(0, 1 - md / 160);                    // 0..1

          var r = 1.2 + wave * 1.6 + near * 3 + surge * wave * 1.5;
          var a = 0.16 + wave * 0.5 + near * 0.6;

          // Mix toward signal-mint with proximity and surge.
          var mix = Math.min(1, near + surge * wave);
          var rC = Math.round(120 + (77 - 120) * mix);
          var gC = Math.round(160 + (255 - 160) * mix);
          var bC = Math.round(190 + (196 - 190) * mix);

          ctx.fillStyle = "rgba(" + rC + "," + gC + "," + bC + "," + Math.min(a, 1) + ")";
          ctx.beginPath();
          ctx.arc(x, y, r, 0, 6.2832);
          ctx.fill();
        }
      }
      if (!reduceMotion) requestAnimationFrame(draw);
    }

    window.addEventListener("resize", function () { resize(); if (reduceMotion) draw(performance.now()); });
    canvas.parentElement.addEventListener("pointermove", function (e) {
      var r = canvas.getBoundingClientRect();
      mouse.x = e.clientX - r.left;
      mouse.y = e.clientY - r.top;
    });
    canvas.parentElement.addEventListener("pointerleave", function () { mouse.x = mouse.y = -9999; });

    resize();
    requestAnimationFrame(draw);
  }

  /* ---------- Show / hide password ---------- */
  var pw = document.querySelector('input[name="password"]');
  var toggle = document.getElementById("toggle-pw");
  if (pw && toggle) {
    toggle.addEventListener("click", function () {
      var show = pw.type === "password";
      pw.type = show ? "text" : "password";
      toggle.textContent = show ? "Hide" : "Show";
      toggle.setAttribute("aria-label", show ? "Hide password" : "Show password");
      toggle.setAttribute("aria-pressed", String(show));
      pw.focus();
    });
  }

  /* ---------- Caps Lock hint ---------- */
  var caps = document.getElementById("caps");
  if (pw && caps) {
    var check = function (e) {
      if (e.getModifierState) caps.hidden = !e.getModifierState("CapsLock");
    };
    pw.addEventListener("keydown", check);
    pw.addEventListener("keyup", check);
    pw.addEventListener("blur", function () { caps.hidden = true; });
  }

  /* ---------- Submit state (prevents double submits) ---------- */
  var form = document.getElementById("login-form");
  var btn = document.getElementById("submit");
  if (form && btn) {
    form.addEventListener("submit", function () {
      btn.classList.add("loading");
      btn.setAttribute("aria-busy", "true");
      var start = performance.now();
      (function ramp(now) {
        surge = Math.min(1, (now - start) / 500);
        if (surge < 1) requestAnimationFrame(ramp);
      })(start);
    });
  }

  // Restore the button if the page is restored from the back/forward cache.
  window.addEventListener("pageshow", function (e) {
    if (e.persisted && btn) { btn.classList.remove("loading"); btn.removeAttribute("aria-busy"); surge = 0; }
  });
})();
