/* Wunderkind LC — Exam Studio admin behaviour.
   Loaded on every admin page from templates/admin/base_site.html. */
(function () {
  "use strict";

  /* ---------------------------------------------------------------------
     One-click actions.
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

    function sync() {
      var count = form.querySelectorAll(".action-select:checked").length;
      bar.classList.toggle("is-armed", count > 0);
      buttons.forEach(function (button) {
        button.disabled = count === 0;
        button.title = count === 0 ? "Select at least one row first" : "";
      });
    }

    form.addEventListener("change", function () { setTimeout(sync, 0); });
    form.addEventListener("click", function (event) {
      if (event.target.id === "action-toggle") setTimeout(sync, 0);
    });
    window.addEventListener("pageshow", sync);
    sync();
  }

  /* ---------------------------------------------------------------------
     Sidebar toggle (header button drives Django's native toggle).
     --------------------------------------------------------------------- */
  function initSidebarToggle() {
    var button = document.getElementById("wk-sidebar-toggle");
    var native = document.getElementById("toggle-nav-sidebar");
    var sidebar = document.getElementById("nav-sidebar");
    if (!sidebar) return;
    document.body.classList.add("wk-has-sidebar");

    function reflect() {
      var open = sidebar.getAttribute("aria-expanded") !== "false";
      document.body.classList.toggle("wk-nav-collapsed", !open);
    }
    reflect();
    if (button && native) {
      button.addEventListener("click", function () {
        native.click();
        setTimeout(reflect, 0);
      });
    }
  }

  /* ---------------------------------------------------------------------
     Command palette (Cmd+K / Ctrl+K): instant keyboard jump to any admin
     list or creation form without hunting through nested menus.
     --------------------------------------------------------------------- */
  function initCommandPalette() {
    var modal = document.getElementById("wk-cmdk");
    var trigger = document.getElementById("wk-cmdk-trigger");
    var input = document.getElementById("wk-cmdk-input");
    var list = document.getElementById("wk-cmdk-list");
    var routesEl = document.getElementById("wk-cmdk-routes");
    if (!modal || !input || !list || !routesEl) return;

    var routes = [];
    try {
      routes = JSON.parse(routesEl.textContent || "[]");
    } catch (e) {
      return;
    }

    var filtered = routes.slice();
    var activeIndex = 0;

    function render() {
      list.innerHTML = "";
      if (!filtered.length) {
        var empty = document.createElement("li");
        empty.className = "wk-cmdk-empty";
        empty.textContent = "No matching pages.";
        list.appendChild(empty);
        return;
      }
      var lastGroup = null;
      filtered.forEach(function (item, idx) {
        if (item.group !== lastGroup) {
          lastGroup = item.group;
          var grp = document.createElement("li");
          grp.className = "wk-cmdk-group";
          grp.textContent = item.group;
          list.appendChild(grp);
        }
        var li = document.createElement("li");
        var a = document.createElement("a");
        a.href = item.url;
        a.className = "wk-cmdk-item" + (idx === activeIndex ? " is-active" : "");
        a.setAttribute("role", "option");
        a.dataset.index = String(idx);
        a.textContent = item.label;
        a.addEventListener("mouseenter", function () {
          setActive(idx);
        });
        li.appendChild(a);
        list.appendChild(li);
      });
    }

    function setActive(idx) {
      if (!filtered.length) return;
      activeIndex = (idx + filtered.length) % filtered.length;
      var items = list.querySelectorAll(".wk-cmdk-item");
      Array.prototype.forEach.call(items, function (el) {
        var on = parseInt(el.dataset.index, 10) === activeIndex;
        el.classList.toggle("is-active", on);
        if (on && el.scrollIntoView) el.scrollIntoView({ block: "nearest" });
      });
    }

    function filter(query) {
      var q = (query || "").trim().toLowerCase();
      if (!q) {
        filtered = routes.slice();
      } else {
        var terms = q.split(/\s+/);
        filtered = routes.filter(function (item) {
          var hay = (item.group + " " + item.label + " " + (item.keywords || "")).toLowerCase();
          return terms.every(function (t) { return hay.indexOf(t) !== -1; });
        });
      }
      activeIndex = 0;
      render();
    }

    function open() {
      modal.hidden = false;
      input.value = "";
      filter("");
      setTimeout(function () { input.focus(); }, 0);
    }

    function close() {
      modal.hidden = true;
    }

    if (trigger) trigger.addEventListener("click", open);
    Array.prototype.forEach.call(modal.querySelectorAll("[data-cmdk-close]"), function (el) {
      el.addEventListener("click", close);
    });

    input.addEventListener("input", function () { filter(input.value); });
    input.addEventListener("keydown", function (e) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setActive(activeIndex + 1);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setActive(activeIndex - 1);
      } else if (e.key === "Enter") {
        if (filtered[activeIndex]) {
          e.preventDefault();
          window.location.href = filtered[activeIndex].url;
        }
      } else if (e.key === "Escape") {
        e.preventDefault();
        close();
      }
    });

    document.addEventListener("keydown", function (e) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (modal.hidden) open();
        else close();
      } else if (e.key === "Escape" && !modal.hidden) {
        close();
      }
    });
  }

  function ready(fn) {
    if (document.readyState !== "loading") fn();
    else document.addEventListener("DOMContentLoaded", fn);
  }

  ready(function () {
    initActions();
    initSidebarToggle();
    initCommandPalette();
  });
})();
