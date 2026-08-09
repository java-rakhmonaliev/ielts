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

  function ready() {
    initExplode();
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
