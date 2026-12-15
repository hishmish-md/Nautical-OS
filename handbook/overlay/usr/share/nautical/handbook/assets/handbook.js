/* Nautical OS Offline User Handbook — Local Interactive Script
 * Zero external dependencies, works fully offline over file://.
 */
(function () {
  "use strict";

  var THEME_KEY = "nautical-handbook-theme";

  function applyTheme(theme) {
    var resolved = theme === "twilight" ? "twilight" : "light";
    document.documentElement.setAttribute("data-theme", resolved);
    var btn = document.getElementById("theme-toggle");
    if (btn) {
      var next = resolved === "twilight" ? "Light" : "Twilight";
      btn.setAttribute("aria-pressed", resolved === "twilight" ? "true" : "false");
      btn.setAttribute("title", "Switch to Nautical " + next + " theme (shortcut: t)");
      var label = btn.querySelector(".theme-label");
      if (label) {
        label.textContent = resolved === "twilight" ? "Twilight" : "Light";
      }
    }
    try {
      window.localStorage.setItem(THEME_KEY, resolved);
    } catch (_err) {
      /* Storage may be unavailable under restricted file:// contexts */
    }
  }

  function initTheme() {
    var saved = null;
    try {
      saved = window.localStorage.getItem(THEME_KEY);
    } catch (_err) {
      saved = null;
    }
    if (saved === "light" || saved === "twilight") {
      applyTheme(saved);
    } else if (
      window.matchMedia &&
      window.matchMedia("(prefers-color-scheme: dark)").matches
    ) {
      applyTheme("twilight");
    } else {
      applyTheme("light");
    }

    var btn = document.getElementById("theme-toggle");
    if (btn) {
      btn.addEventListener("click", function () {
        var cur = document.documentElement.getAttribute("data-theme");
        applyTheme(cur === "twilight" ? "light" : "twilight");
      });
    }
  }

  function initPrintButton() {
    var btn = document.getElementById("print-btn");
    if (btn) {
      btn.addEventListener("click", function () {
        window.print();
      });
    }
  }

  function initMobileMenu() {
    var toggle = document.getElementById("menu-toggle");
    var sidebar = document.getElementById("sidebar");
    if (!toggle || !sidebar) return;

    function closeMenu() {
      sidebar.classList.remove("open");
      toggle.setAttribute("aria-expanded", "false");
    }

    toggle.addEventListener("click", function () {
      var isOpen = sidebar.classList.toggle("open");
      toggle.setAttribute("aria-expanded", isOpen ? "true" : "false");
    });

    sidebar.addEventListener("click", function (ev) {
      if (ev.target && ev.target.tagName === "A") {
        closeMenu();
      }
    });

    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") closeMenu();
    });
  }

  function buildPageToc() {
    var container = document.getElementById("page-toc-list");
    var main = document.getElementById("main-content");
    if (!container || !main) return;
    var headings = main.querySelectorAll("h2[id]");
    if (!headings.length) {
      var wrap = container.closest(".page-toc");
      if (wrap) wrap.style.display = "none";
      return;
    }
    var frag = document.createDocumentFragment();
    for (var i = 0; i < headings.length; i++) {
      var h = headings[i];
      var li = document.createElement("li");
      var a = document.createElement("a");
      a.href = "#" + h.id;
      a.textContent = h.textContent.trim();
      li.appendChild(a);
      frag.appendChild(li);
    }
    container.appendChild(frag);
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function highlightText(text, tokens) {
    var escaped = escapeHtml(text);
    for (var i = 0; i < tokens.length; i++) {
      var tok = tokens[i].replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      if (tok.length < 2) continue;
      escaped = escaped.replace(new RegExp("(" + tok + ")", "gi"), "<mark>$1</mark>");
    }
    return escaped;
  }

  function buildSnippet(text, tokens) {
    var lower = text.toLowerCase();
    var pos = -1;
    for (var i = 0; i < tokens.length; i++) {
      var idx = lower.indexOf(tokens[i]);
      if (idx !== -1 && (pos === -1 || idx < pos)) pos = idx;
    }
    if (pos === -1) pos = 0;
    var start = Math.max(0, pos - 42);
    var end = Math.min(text.length, start + 150);
    var slice = text.slice(start, end).trim();
    if (start > 0) slice = "…" + slice;
    if (end < text.length) slice = slice + "…";
    return highlightText(slice, tokens);
  }

  function initSearch() {
    var input = document.getElementById("handbook-search");
    var resultsEl = document.getElementById("search-results");
    if (!input || !resultsEl) return;

    var index = Array.isArray(window.NAUTICAL_SEARCH_INDEX)
      ? window.NAUTICAL_SEARCH_INDEX
      : [];
    var activeIdx = -1;

    function closeResults() {
      resultsEl.classList.remove("open");
      resultsEl.innerHTML = "";
      input.setAttribute("aria-expanded", "false");
      activeIdx = -1;
    }

    function setActive(newIdx) {
      var items = resultsEl.querySelectorAll(".search-item");
      if (!items.length) return;
      if (newIdx < 0) newIdx = items.length - 1;
      if (newIdx >= items.length) newIdx = 0;
      for (var i = 0; i < items.length; i++) {
        items[i].classList.toggle("active", i === newIdx);
      }
      activeIdx = newIdx;
      items[newIdx].scrollIntoView({ block: "nearest" });
    }

    function runSearch(rawQuery) {
      var q = rawQuery.trim().toLowerCase();
      if (!q) {
        closeResults();
        return;
      }
      var tokens = q.split(/\s+/).filter(Boolean);
      var scored = [];

      for (var i = 0; i < index.length; i++) {
        var entry = index[i];
        var titleL = (entry.title || "").toLowerCase();
        var pageL = (entry.pageTitle || "").toLowerCase();
        var kwL = (entry.keywords || "").toLowerCase();
        var bodyL = (entry.text || "").toLowerCase();

        var score = 0;
        var matchedAll = true;

        for (var t = 0; t < tokens.length; t++) {
          var tok = tokens[t];
          var tokScore = 0;
          if (titleL.indexOf(tok) !== -1) tokScore += 12;
          if (kwL.indexOf(tok) !== -1) tokScore += 8;
          if (pageL.indexOf(tok) !== -1) tokScore += 5;
          if (bodyL.indexOf(tok) !== -1) tokScore += 3;
          if (tokScore === 0) {
            matchedAll = false;
            break;
          }
          score += tokScore;
        }

        if (matchedAll && score > 0) {
          if (titleL.indexOf(q) !== -1) score += 10;
          scored.push({ entry: entry, score: score });
        }
      }

      scored.sort(function (a, b) {
        return b.score - a.score;
      });

      var top = scored.slice(0, 12);
      var html =
        '<div class="search-status" role="status">' +
        (top.length
          ? top.length + " matching section" + (top.length === 1 ? "" : "s")
          : "No matching sections found for \"" + escapeHtml(rawQuery.trim()) + "\"") +
        "</div>";

      for (var k = 0; k < top.length; k++) {
        var item = top[k].entry;
        var href = item.url + (item.anchor ? "#" + item.anchor : "");
        html +=
          '<a class="search-item" role="option" href="' +
          escapeHtml(href) +
          '">' +
          '<div class="search-item-title"><span>' +
          highlightText(item.title, tokens) +
          '</span><span class="search-item-page">' +
          escapeHtml(item.pageTitle) +
          "</span></div>" +
          '<div class="search-item-snippet">' +
          buildSnippet(item.text, tokens) +
          "</div></a>";
      }

      resultsEl.innerHTML = html;
      resultsEl.classList.add("open");
      input.setAttribute("aria-expanded", "true");
      activeIdx = -1;
    }

    input.addEventListener("input", function () {
      runSearch(input.value);
    });

    input.addEventListener("focus", function () {
      if (input.value.trim()) runSearch(input.value);
    });

    input.addEventListener("keydown", function (ev) {
      if (!resultsEl.classList.contains("open")) return;
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        setActive(activeIdx + 1);
      } else if (ev.key === "ArrowUp") {
        ev.preventDefault();
        setActive(activeIdx - 1);
      } else if (ev.key === "Enter") {
        var items = resultsEl.querySelectorAll(".search-item");
        if (items.length) {
          ev.preventDefault();
          var target = activeIdx >= 0 ? items[activeIdx] : items[0];
          window.location.href = target.getAttribute("href");
          closeResults();
        }
      } else if (ev.key === "Escape") {
        closeResults();
        input.blur();
      }
    });

    document.addEventListener("click", function (ev) {
      if (!resultsEl.contains(ev.target) && ev.target !== input) {
        closeResults();
      }
    });

    /* Global keyboard shortcuts */
    document.addEventListener("keydown", function (ev) {
      var tag = ev.target && ev.target.tagName ? ev.target.tagName.toLowerCase() : "";
      var editing = tag === "input" || tag === "textarea" || tag === "select" || (ev.target && ev.target.isContentEditable);
      if (editing || ev.ctrlKey || ev.metaKey || ev.altKey) return;

      if (ev.key === "/") {
        ev.preventDefault();
        input.focus();
        input.select();
      } else if (ev.key === "t" || ev.key === "T") {
        var cur = document.documentElement.getAttribute("data-theme");
        applyTheme(cur === "twilight" ? "light" : "twilight");
      } else if (ev.key === "p" || ev.key === "P") {
        ev.preventDefault();
        window.print();
      }
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    initTheme();
    initPrintButton();
    initMobileMenu();
    buildPageToc();
    initSearch();
  });
})();
