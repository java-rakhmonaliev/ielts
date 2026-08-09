/* Wunderkind platform — motion + theme. No dependencies. Respects
   prefers-reduced-motion for everything animated. */
(function () {
  "use strict";
  var root = document.documentElement;
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ── Light / dark toggle ─────────────────────────────── */
  var btn = document.getElementById("pf-theme");
  function current() {
    var set = root.getAttribute("data-theme");
    if (set) return set;
    return (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) ? "light" : "dark";
  }
  if (btn) {
    btn.addEventListener("click", function () {
      var next = current() === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      try { localStorage.setItem("wk-theme", next); } catch (e) {}
    });
  }

  /* ── Scroll reveal + staggered children ──────────────── */
  function revealAll() {
    document.querySelectorAll(".pf-reveal, .pf-stagger, .pf-underline").forEach(function (el) { el.classList.add("in"); });
    document.querySelectorAll("[data-countup]").forEach(setFinal);
  }

  function initStagger() {
    document.querySelectorAll(".pf-stagger").forEach(function (w) {
      Array.prototype.forEach.call(w.children, function (c, i) { c.style.setProperty("--i", i); });
    });
  }

  /* ── Count-up numbers (bands, prices) ────────────────── */
  function setFinal(el) { el.textContent = el.getAttribute("data-countup"); }
  function countUp(el) {
    if (el._counted) return; el._counted = true;
    var raw = el.getAttribute("data-countup");
    var target = parseFloat(raw);
    if (isNaN(target)) { setFinal(el); return; }
    var decimals = (raw.split(".")[1] || "").length;
    var start = performance.now(), dur = 900;
    (function step(now) {
      var k = Math.min(1, (now - start) / dur);
      var eased = 1 - Math.pow(1 - k, 3);
      el.textContent = (target * eased).toFixed(decimals);
      if (k < 1) requestAnimationFrame(step); else el.textContent = target.toFixed(decimals);
    })(start);
  }

  /* ── Exploded-view assembly (scroll-driven) ──────────── */
  function initExplode() {
    var track = document.querySelector(".pf-explode-track");
    if (!track) return;
    var stage = track.querySelector(".pf-explode-stage");
    var pieces = Array.prototype.slice.call(track.querySelectorAll(".pf-xc:not(.pf-xc-core)"));
    var core = track.querySelector(".pf-xc-core");
    if (reduce) return; // CSS static-layout fallback handles it

    var ticking = false;
    function apply() {
      ticking = false;
      var rect = track.getBoundingClientRect();
      var span = track.offsetHeight - (stage ? stage.offsetHeight : window.innerHeight);
      // progress: 0 while the track top is at/below viewport top, 1 once scrolled through
      var p = span > 0 ? Math.min(1, Math.max(0, -rect.top / span)) : 1;
      // ease the assembly so it "locks" with a liquid settle
      var e = 1 - Math.pow(1 - p, 3);
      pieces.forEach(function (el) {
        var ex = parseFloat(el.getAttribute("data-ex") || 0);
        var ey = parseFloat(el.getAttribute("data-ey") || 0);
        var er = parseFloat(el.getAttribute("data-er") || 0);
        var k = 1 - e; // 1 = fully exploded, 0 = locked
        el.style.transform = "translate(" + (ex * k) + "px," + (ey * k) + "px) rotate(" + (er * k) + "deg) scale(" + (0.82 + 0.18 * e) + ")";
        el.style.opacity = (0.12 + 0.88 * e).toFixed(3);
      });
      if (core) core.style.transform = "scale(" + (0.9 + 0.1 * e) + ")";
    }
    function onScroll() { if (!ticking) { ticking = true; requestAnimationFrame(apply); } }
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
    apply();
  }

  /* ── Scroll progress bar ─────────────────────────────── */
  function initProgress() {
    var bar = document.createElement("div");
    bar.className = "pf-progress";
    document.body.appendChild(bar);
    function upd() {
      var h = document.documentElement;
      var max = h.scrollHeight - h.clientHeight;
      bar.style.width = (max > 0 ? (h.scrollTop / max) * 100 : 0) + "%";
    }
    window.addEventListener("scroll", upd, { passive: true });
    window.addEventListener("resize", upd);
    upd();
  }

  /* ── Pointer tilt on glass cards ─────────────────────── */
  function initTilt() {
    if (reduce || (window.matchMedia && window.matchMedia("(hover: none)").matches)) return;
    document.querySelectorAll("[data-tilt]").forEach(function (el) {
      el.addEventListener("pointermove", function (e) {
        var r = el.getBoundingClientRect();
        var px = (e.clientX - r.left) / r.width - 0.5;
        var py = (e.clientY - r.top) / r.height - 0.5;
        el.style.transform = "perspective(820px) rotateX(" + (-py * 6).toFixed(2) + "deg) rotateY(" +
          (px * 8).toFixed(2) + "deg) translateY(-6px) scale(1.012)";
      });
      el.addEventListener("pointerleave", function () { el.style.transform = ""; });
    });
  }

  /* ── One-shot confetti burst (celebration) ───────────── */
  function burstConfetti() {
    if (reduce) return;
    var c = document.createElement("canvas");
    c.className = "pf-burst";
    document.body.appendChild(c);
    var ctx = c.getContext("2d");
    var W = c.width = window.innerWidth, H = c.height = window.innerHeight;
    var colors = ["#F5C800", "#E63B2E", "#7c5cff", "#3ba1ff", "#2ec77a", "#ff8a3d"];
    var parts = [];
    for (var i = 0; i < 150; i++) {
      parts.push({
        x: W / 2 + (Math.random() - 0.5) * 120, y: H * 0.30,
        vx: (Math.random() - 0.5) * 15, vy: -(5 + Math.random() * 11), g: 0.26,
        a: Math.random() * 6.28, va: (Math.random() - 0.5) * 0.34,
        l: 6 + Math.random() * 8, col: colors[(Math.random() * colors.length) | 0], life: 1,
      });
    }
    var t0 = performance.now();
    (function frame(t) {
      ctx.clearRect(0, 0, W, H);
      var alive = false;
      for (var i = 0; i < parts.length; i++) {
        var p = parts[i];
        p.vy += p.g; p.x += p.vx; p.y += p.vy; p.a += p.va; p.life -= 0.007;
        if (p.life <= 0 || p.y > H + 24) continue;
        alive = true;
        ctx.save(); ctx.globalAlpha = Math.max(0, p.life); ctx.translate(p.x, p.y); ctx.rotate(p.a);
        ctx.fillStyle = p.col; ctx.fillRect(-p.l / 2, -p.l / 4, p.l, p.l / 2); ctx.restore();
      }
      if (alive && t - t0 < 3800) requestAnimationFrame(frame); else c.remove();
    })(t0);
  }

  /* ── FAQ accordion ───────────────────────────────────── */
  function initFaq() {
    document.querySelectorAll(".pf-faq-q").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = btn.closest(".pf-faq-item");
        var open = item.classList.toggle("open");
        btn.setAttribute("aria-expanded", open ? "true" : "false");
      });
    });
  }

  function ready() {
    initExplode();
    initProgress();
    initTilt();
    initFaq();
    if (document.querySelector("[data-celebrate]")) setTimeout(burstConfetti, 350);
    if (reduce || !("IntersectionObserver" in window)) { revealAll(); return; }
    initStagger();
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (!e.isIntersecting) return;
        e.target.classList.add("in");
        if (e.target.hasAttribute("data-countup")) countUp(e.target);
        e.target.querySelectorAll && e.target.querySelectorAll("[data-countup]").forEach(countUp);
        io.unobserve(e.target);
      });
    }, { threshold: 0.16, rootMargin: "0px 0px -8% 0px" });

    document.querySelectorAll(".pf-reveal, .pf-stagger, .pf-underline").forEach(function (el) { io.observe(el); });
    document.querySelectorAll("[data-countup]").forEach(function (el) {
      if (!el.closest(".pf-reveal, .pf-stagger")) io.observe(el);
    });
  }

  if (document.readyState !== "loading") ready();
  else document.addEventListener("DOMContentLoaded", ready);
})();
