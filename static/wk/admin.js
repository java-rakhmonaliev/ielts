/* Wunderkind LC — Exam Studio admin behaviour.
   Loaded on every admin page from templates/admin/base_site.html. */
(function () {
  "use strict";

  /* ---------------------------------------------------------------------
     One-click actions.

     templates/admin/actions.html keeps Django's own <select name="action">
     and "Run" button in the DOM (visually hidden) because admin/js/actions.js
     depends on both. The visible buttons just set that select and click Run,
     so every behaviour Django attaches to it — the unsaved-list_editable
     warning in particular — still fires.
     --------------------------------------------------------------------- */
  function initActions() {
    var bar = document.querySelector("[data-wk-actions]");
    if (!bar) return;

    var form = bar.closest("form");
    var select = bar.querySelector("select[name=action]");
    var runButton = bar.querySelector("button[name=index]");
    var buttons = Array.prototype.slice.call(bar.querySelectorAll("[data-wk-action]"));
    if (!form || !select || !runButton || !buttons.length) return;

    buttons.forEach(function (button) {
      button.addEventListener("click", function () {
        select.value = button.dataset.wkAction;
        runButton.click();
      });
    });

    // An action without a selected row only produces "Items must be selected",
    // so say so up front rather than letting the click fail.
    function sync() {
      var count = form.querySelectorAll(".action-select:checked").length;
      bar.classList.toggle("is-armed", count > 0);
      buttons.forEach(function (button) {
        button.disabled = count === 0;
        button.title = count === 0 ? "Select at least one row first" : "";
      });
    }

    // Django's own handlers run on the same change event (and the select-all
    // toggle updates checkboxes inside one), so recount after they finish.
    form.addEventListener("change", function () { setTimeout(sync, 0); });
    form.addEventListener("click", function (event) {
      if (event.target.id === "action-toggle") setTimeout(sync, 0);
    });
    window.addEventListener("pageshow", sync);
    sync();
  }

  /* ---------------------------------------------------------------------
     Reveal cards on first paint. Skipped entirely when the visitor prefers
     reduced motion, and never applied to a page fragment that is already
     scrolled into view.
     --------------------------------------------------------------------- */
  function initReveal() {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    var targets = document.querySelectorAll(".wk-card, .wk-help, .wk-dash-intro, .wk-workflow");
    Array.prototype.forEach.call(targets, function (el, i) {
      el.style.animationDelay = Math.min(i * 45, 180) + "ms";
      el.classList.add("wk-reveal");
    });
  }

  function ready(fn) {
    if (document.readyState !== "loading") fn();
    else document.addEventListener("DOMContentLoaded", fn);
  }

  ready(function () {
    initActions();
    initReveal();
  });
})();
