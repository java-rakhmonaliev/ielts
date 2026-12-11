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

  /* ── Scroll reveal + staggered/materialized children ─── */
  var REVEAL_SEL = ".pf-reveal, .pf-stagger, .pf-materialize, .pf-underline";
  function revealAll() {
    document.querySelectorAll(REVEAL_SEL).forEach(function (el) { el.classList.add("in"); });
    document.querySelectorAll("[data-countup]").forEach(setFinal);
  }

  function initStagger() {
    document.querySelectorAll(".pf-stagger, .pf-materialize").forEach(function (w) {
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

  /* ── A velocity-aware spring (animates from the current value, accepts a
     release velocity, interruptible) — apple-design §4/§5. ─────────────── */
  function spring(from, to, velocity, onUpdate, onDone, opts) {
    opts = opts || {};
    var stiffness = opts.stiffness || 240, damping = opts.damping || 28, mass = opts.mass || 1;
    var x = from, v = velocity || 0, last = performance.now(), raf;
    function step(now) {
      var dt = Math.min(0.064, (now - last) / 1000); last = now;
      var a = (-stiffness * (x - to) - damping * v) / mass;
      v += a * dt; x += v * dt;
      if (Math.abs(v) < 0.6 && Math.abs(x - to) < 0.6) { onUpdate(to); if (onDone) onDone(); return; }
      onUpdate(x); raf = requestAnimationFrame(step);
    }
    raf = requestAnimationFrame(step);
    return function cancel() { cancelAnimationFrame(raf); };
  }

  /* ── Draggable bottom-sheet (booking confirm) ───────────
     Progressive enhancement: a link with [data-sheet] fetches its target,
     drops the confirm form into a sheet that springs up. Drag the grab handle
     to dismiss — 1:1 tracking, rubber-band at the top, release velocity handed
     to the spring, momentum decides open-vs-close. Falls back to navigation. */
  function rubber(over) { return (over * 0.55 * 300) / (300 + 0.55 * Math.abs(over)); }

  function openSheet(bodyHTML) {
    var scrim = document.createElement("div"); scrim.className = "pf-scrim";
    var sheet = document.createElement("div"); sheet.className = "pf-sheet";
    sheet.setAttribute("role", "dialog"); sheet.setAttribute("aria-modal", "true");
    sheet.innerHTML =
      '<button class="pf-sheet-grab" aria-label="Close">​</button>' +
      '<div class="pf-sheet-body">' + bodyHTML + '</div>';
    document.body.appendChild(scrim); document.body.appendChild(sheet);
    document.documentElement.style.overflow = "hidden";

    var H = sheet.offsetHeight, y = H, cancelSpring = null;
    function set(v) { y = v; sheet.style.transform = "translateY(" + v + "px)"; scrim.style.opacity = Math.max(0, 1 - v / H); }
    set(H);
    function close(vel) {
      if (cancelSpring) cancelSpring();
      cancelSpring = spring(y, H, vel || 0, set, function () {
        document.documentElement.style.overflow = ""; scrim.remove(); sheet.remove();
      }, { stiffness: 260, damping: 30 });
    }
    function openTo() { if (cancelSpring) cancelSpring(); cancelSpring = spring(y, 0, 0, set, null, { stiffness: 240, damping: 26 }); }
    requestAnimationFrame(openTo);
    scrim.addEventListener("click", function () { close(0); });
    document.addEventListener("keydown", function esc(e) { if (e.key === "Escape") { close(0); document.removeEventListener("keydown", esc); } });

    // Drag on the grab handle (and header area)
    var grab = sheet.querySelector(".pf-sheet-grab");
    var dragging = false, startPtr = 0, startY = 0, hist = [];
    function onDown(e) {
      dragging = true; if (cancelSpring) cancelSpring();
      startPtr = e.clientY; startY = y; hist = [[performance.now(), e.clientY]];
      grab.setPointerCapture && grab.setPointerCapture(e.pointerId);
    }
    function onMove(e) {
      if (!dragging) return;
      var dy = e.clientY - startPtr, ny = startY + dy;
      if (ny < 0) ny = -rubber(-ny);           // resist past the top
      set(ny);
      hist.push([performance.now(), e.clientY]); if (hist.length > 5) hist.shift();
    }
    function onUp() {
      if (!dragging) return; dragging = false;
      var vel = 0;
      if (hist.length > 1) { var a = hist[0], b = hist[hist.length - 1]; var dt = (b[0] - a[0]) / 1000; if (dt > 0) vel = (b[1] - a[1]) / dt; }
      var projected = y + vel * 0.1;            // momentum projection (§6)
      if (projected > H * 0.4 || vel > 900) close(vel); else openTo();
    }
    grab.addEventListener("pointerdown", onDown);
    grab.addEventListener("pointermove", onMove);
    grab.addEventListener("pointerup", onUp);
    grab.addEventListener("pointercancel", onUp);
    return sheet;
  }

  function initSheets() {
    if (reduce || !window.fetch) return; // no-JS/reduced -> the link just navigates
    document.querySelectorAll("a[data-sheet]").forEach(function (link) {
      link.addEventListener("click", function (e) {
        e.preventDefault();
        fetch(link.href, { headers: { "X-Requested-With": "fetch" } })
          .then(function (r) { return r.text(); })
          .then(function (html) {
            var doc = new DOMParser().parseFromString(html, "text/html");
            var page = doc.querySelector(".pf-page");
            if (!page) { window.location.href = link.href; return; }
            var back = page.querySelector(".pf-backlink"); if (back) back.remove();
            openSheet(page.innerHTML);
          })
          .catch(function () { window.location.href = link.href; });
      });
    });
  }

  /* ── Magnetic sliding pill indicator for top nav dock ─── */
  function initNavDock() {
    var dock = document.querySelector("[data-nav-dock]");
    if (!dock) return;
    var slider = dock.querySelector(".pf-nav-slider");
    var links = Array.prototype.slice.call(dock.querySelectorAll(".pf-navlink"));
    if (!slider || !links.length) return;
    var active = dock.querySelector(".pf-navlink.active");

    function moveTo(el) {
      if (!el) {
        slider.style.opacity = "0";
        return;
      }
      slider.style.width = el.offsetWidth + "px";
      slider.style.transform = "translateX(" + el.offsetLeft + "px)";
      slider.style.opacity = "1";
    }

    if (active) {
      moveTo(active);
      // Enable smooth transitions only after first paint so initial placement doesn't slide from 0.
      requestAnimationFrame(function () { dock.classList.add("is-ready"); });
    } else {
      dock.classList.add("is-ready");
    }

    links.forEach(function (link) {
      link.addEventListener("mouseenter", function () { moveTo(link); });
      link.addEventListener("focus", function () { moveTo(link); });
    });
    dock.addEventListener("mouseleave", function () { moveTo(active); });
    dock.addEventListener("focusout", function (e) {
      if (!dock.contains(e.relatedTarget)) moveTo(active);
    });
    window.addEventListener("resize", function () { moveTo(active); });
  }

  function ready() {
    initNavDock();
    initExplode();
    initProgress();
    initTilt();
    initFaq();
    initSheets();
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

    document.querySelectorAll(REVEAL_SEL).forEach(function (el) { io.observe(el); });
    document.querySelectorAll("[data-countup]").forEach(function (el) {
      if (!el.closest(".pf-reveal, .pf-stagger, .pf-materialize")) io.observe(el);
    });
  }

  if (document.readyState !== "loading") ready();
  else document.addEventListener("DOMContentLoaded", ready);
})();
