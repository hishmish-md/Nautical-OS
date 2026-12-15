(function () {
  "use strict";

  var root = document.documentElement;
  root.classList.add("enhanced");

  var chapters = Array.prototype.slice.call(document.querySelectorAll(".chapter"));
  if (!chapters.length) {
    return;
  }

  var chapterMap = {};
  var chapterOrder = [];
  var searchDocs = [];

  for (var i = 0; i < chapters.length; i++) {
    var art = chapters[i];
    var id = art.getAttribute("data-chapter") || art.id;
    var label = art.getAttribute("data-label") || id;
    var section = art.getAttribute("data-section") || "";
    var bodyEl = art.querySelector(".chapter-body");
    var rawText = bodyEl ? bodyEl.textContent || "" : "";
    var normalizedText = rawText.replace(/\s+/g, " ").trim();
    var headings = [];
    var currentSection = null;
    if (bodyEl) {
      var children = bodyEl.children;
      for (var c = 0; c < children.length; c++) {
        var el = children[c];
        if ((el.tagName === "H2" || el.tagName === "H3") && el.id) {
          var hText = (el.textContent || "").trim();
          currentSection = {
            id: el.id,
            level: el.tagName === "H3" ? 3 : 2,
            text: hText,
            lower: hText.toLowerCase(),
            bodyLower: ""
          };
          headings.push(currentSection);
        } else if (currentSection) {
          currentSection.bodyLower += " " + (el.textContent || "").toLowerCase();
        }
      }
    }

    chapterMap[id] = art;
    chapterOrder.push(id);
    searchDocs.push({
      id: id,
      label: label,
      labelLower: label.toLowerCase(),
      section: section,
      sectionLower: section.toLowerCase(),
      text: normalizedText,
      textLower: normalizedText.toLowerCase(),
      headings: headings
    });
  }

  var navLinks = Array.prototype.slice.call(document.querySelectorAll("[data-chapter-link]"));
  var liveStatus = document.getElementById("live-status");
  var backBtn = document.getElementById("nav-back");
  var forwardBtn = document.getElementById("nav-forward");
  var themeBtn = document.getElementById("theme-toggle");
  var themeLabel = document.getElementById("theme-label");
  var printBtn = document.getElementById("print-btn");
  var menuBtn = document.getElementById("menu-toggle");
  var drawerCloseBtn = document.getElementById("drawer-close");
  var drawerBackdrop = document.getElementById("drawer-backdrop");
  var sidebar = document.getElementById("sidebar");
  var searchInput = document.getElementById("search-input");
  var searchClear = document.getElementById("search-clear");
  var searchResults = document.getElementById("search-results");
  var chapterNav = document.getElementById("chapter-nav");
  var outlineRail = document.getElementById("outline-rail");
  var outlineList = document.getElementById("outline-list");
  var inlineOutline = document.getElementById("inline-outline");
  var inlineOutlineList = document.getElementById("inline-outline-list");

  var activeChapterId = chapterOrder[0];
  var historyStack = [];
  var historyIndex = -1;
  var activeObserver = null;

  function announce(message) {
    if (!liveStatus) {
      return;
    }
    liveStatus.textContent = "";
    window.setTimeout(function () {
      liveStatus.textContent = message;
    }, 20);
  }

  function updateHistoryButtons() {
    if (backBtn) {
      backBtn.disabled = historyIndex <= 0;
    }
    if (forwardBtn) {
      forwardBtn.disabled = historyIndex < 0 || historyIndex >= historyStack.length - 1;
    }
  }

  function recordHash(hashValue) {
    if (historyIndex >= 0 && historyStack[historyIndex] === hashValue) {
      updateHistoryButtons();
      return;
    }
    if (historyIndex > 0 && historyStack[historyIndex - 1] === hashValue) {
      historyIndex -= 1;
      updateHistoryButtons();
      return;
    }
    if (historyIndex >= 0 && historyIndex + 1 < historyStack.length && historyStack[historyIndex + 1] === hashValue) {
      historyIndex += 1;
      updateHistoryButtons();
      return;
    }
    historyStack = historyStack.slice(0, historyIndex + 1);
    historyStack.push(hashValue);
    historyIndex = historyStack.length - 1;
    updateHistoryButtons();
  }

  function closeDrawer(restoreFocus) {
    if (!sidebar) {
      return;
    }
    var wasOpen = sidebar.classList.contains("is-open");
    sidebar.classList.remove("is-open");
    if (drawerBackdrop) {
      drawerBackdrop.hidden = true;
    }
    if (menuBtn) {
      menuBtn.setAttribute("aria-expanded", "false");
      if (restoreFocus && wasOpen) {
        menuBtn.focus();
      }
    }
  }

  function openDrawer() {
    if (!sidebar) {
      return;
    }
    sidebar.classList.add("is-open");
    if (drawerBackdrop) {
      drawerBackdrop.hidden = false;
    }
    if (menuBtn) {
      menuBtn.setAttribute("aria-expanded", "true");
    }
    if (searchInput) {
      searchInput.focus();
    }
  }

  function clearChildren(el) {
    while (el && el.firstChild) {
      el.removeChild(el.firstChild);
    }
  }

  function buildOutlineFor(chapterId) {
    var doc = null;
    for (var i = 0; i < searchDocs.length; i++) {
      if (searchDocs[i].id === chapterId) {
        doc = searchDocs[i];
        break;
      }
    }

    clearChildren(outlineList);
    clearChildren(inlineOutlineList);

    if (activeObserver) {
      activeObserver.disconnect();
      activeObserver = null;
    }

    if (!doc || doc.headings.length < 2) {
      if (outlineRail) {
        outlineRail.hidden = true;
      }
      if (inlineOutline) {
        inlineOutline.hidden = true;
        inlineOutline.open = false;
      }
      return;
    }

    var railLinks = {};
    for (var j = 0; j < doc.headings.length; j++) {
      var heading = doc.headings[j];

      var li = document.createElement("li");
      li.className = "outline-item level-" + heading.level;
      var a = document.createElement("a");
      a.href = "#" + heading.id;
      a.textContent = heading.text;
      li.appendChild(a);
      if (outlineList) {
        outlineList.appendChild(li);
      }
      railLinks[heading.id] = a;

      var inlineLi = document.createElement("li");
      inlineLi.className = "outline-item level-" + heading.level;
      var inlineA = document.createElement("a");
      inlineA.href = "#" + heading.id;
      inlineA.textContent = heading.text;
      inlineA.addEventListener("click", function () {
        if (inlineOutline) {
          inlineOutline.open = false;
        }
      });
      inlineLi.appendChild(inlineA);
      if (inlineOutlineList) {
        inlineOutlineList.appendChild(inlineLi);
      }
    }

    if (outlineRail) {
      outlineRail.hidden = false;
    }
    if (inlineOutline) {
      inlineOutline.hidden = false;
      inlineOutline.open = false;
    }

    if ("IntersectionObserver" in window) {
      var activeEl = chapterMap[chapterId];
      var targets = activeEl ? activeEl.querySelectorAll("h2[id], h3[id]") : [];
      activeObserver = new IntersectionObserver(
        function (entries) {
          for (var k = 0; k < entries.length; k++) {
            if (entries[k].isIntersecting) {
              var currentId = entries[k].target.id;
              Object.keys(railLinks).forEach(function (key) {
                railLinks[key].classList.toggle("is-current", key === currentId);
              });
              break;
            }
          }
        },
        { rootMargin: "-15% 0px -70% 0px", threshold: 0 }
      );
      for (var t = 0; t < targets.length; t++) {
        activeObserver.observe(targets[t]);
      }
    }
  }

  function resolveHashTarget(rawHash) {
    var clean = (rawHash || "").replace(/^#/, "").trim();
    if (!clean) {
      return { chapterId: chapterOrder[0], targetId: null };
    }
    if (chapterMap[clean]) {
      return { chapterId: clean, targetId: null };
    }
    var splitAt = clean.indexOf("--");
    if (splitAt > 0) {
      var maybeChapter = clean.slice(0, splitAt);
      if (chapterMap[maybeChapter] && document.getElementById(clean)) {
        return { chapterId: maybeChapter, targetId: clean };
      }
    }
    return { chapterId: chapterOrder[0], targetId: null };
  }

  function showLocation(rawHash, options) {
    var opts = options || {};
    var resolved = resolveHashTarget(rawHash);
    var nextChapterId = resolved.chapterId;
    var targetId = resolved.targetId;

    activeChapterId = nextChapterId;

    for (var i = 0; i < chapters.length; i++) {
      var art = chapters[i];
      var isCurrent = art.getAttribute("data-chapter") === nextChapterId;
      art.classList.toggle("is-active", isCurrent);
    }

    for (var j = 0; j < navLinks.length; j++) {
      var link = navLinks[j];
      if (link.getAttribute("data-chapter-link") === nextChapterId) {
        link.setAttribute("aria-current", "page");
      } else {
        link.removeAttribute("aria-current");
      }
    }

    buildOutlineFor(nextChapterId);

    var canonicalHash = "#" + (targetId || nextChapterId);
    recordHash(canonicalHash);

    var activeArticle = chapterMap[nextChapterId];
    var focusEl = null;

    if (targetId) {
      focusEl = document.getElementById(targetId);
      if (focusEl) {
        focusEl.scrollIntoView({ behavior: "auto", block: "start" });
      }
    } else {
      window.scrollTo(0, 0);
      focusEl = activeArticle ? activeArticle.querySelector("h1") : null;
    }

    if (opts.moveFocus !== false && focusEl) {
      if (!focusEl.hasAttribute("tabindex")) {
        focusEl.setAttribute("tabindex", "-1");
      }
      focusEl.focus({ preventScroll: true });
    }

    var chapterTitle = activeArticle ? activeArticle.getAttribute("data-label") || nextChapterId : nextChapterId;
    document.title = chapterTitle + " · Nautical Owner Manual";

    if (opts.announce !== false) {
      if (targetId && focusEl) {
        announce(chapterTitle + ", " + (focusEl.textContent || "").trim());
      } else {
        announce("Chapter " + chapterTitle);
      }
    }
  }

  function navigateToHash(hashValue) {
    closeDrawer(false);
    var targetHash = hashValue.charAt(0) === "#" ? hashValue : "#" + hashValue;
    if (window.location.hash === targetHash) {
      showLocation(targetHash, { moveFocus: true, announce: true });
    } else {
      window.location.hash = targetHash;
    }
  }

  window.addEventListener("hashchange", function () {
    showLocation(window.location.hash, { moveFocus: true, announce: true });
  });

  document.addEventListener("click", function (event) {
    var link = event.target.closest("a[href^='#']");
    if (!link) {
      return;
    }
    var href = link.getAttribute("href");
    if (!href || href === "#main-content") {
      return;
    }
    var resolved = resolveHashTarget(href);
    if (!chapterMap[resolved.chapterId]) {
      return;
    }
    event.preventDefault();
    navigateToHash(href);
  });

  if (backBtn) {
    backBtn.addEventListener("click", function () {
      if (historyIndex > 0) {
        window.history.back();
      }
    });
  }

  if (forwardBtn) {
    forwardBtn.addEventListener("click", function () {
      if (historyIndex >= 0 && historyIndex < historyStack.length - 1) {
        window.history.forward();
      }
    });
  }

  if (printBtn) {
    printBtn.addEventListener("click", function () {
      window.print();
    });
  }

  function currentThemeIsDark() {
    var explicit = root.getAttribute("data-theme");
    if (explicit === "dark") {
      return true;
    }
    if (explicit === "light") {
      return false;
    }
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  }

  function syncThemeButton() {
    var dark = currentThemeIsDark();
    if (themeBtn) {
      themeBtn.setAttribute("aria-pressed", dark ? "true" : "false");
    }
    if (themeLabel) {
      themeLabel.textContent = dark ? "Light" : "Twilight";
    }
  }

  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      var next = currentThemeIsDark() ? "light" : "dark";
      root.setAttribute("data-theme", next);
      syncThemeButton();
      announce(next === "dark" ? "Twilight theme active" : "Light theme active");
    });
  }
  syncThemeButton();

  if (menuBtn) {
    menuBtn.addEventListener("click", function () {
      if (sidebar && sidebar.classList.contains("is-open")) {
        closeDrawer(true);
      } else {
        openDrawer();
      }
    });
  }

  if (drawerCloseBtn) {
    drawerCloseBtn.addEventListener("click", function () {
      closeDrawer(true);
    });
  }

  if (drawerBackdrop) {
    drawerBackdrop.addEventListener("click", function () {
      closeDrawer(true);
    });
  }

  /* Search within chapter titles, headings, and contents */
  function tokenizeQuery(raw) {
    var cleaned = raw.trim().toLowerCase();
    if (!cleaned) {
      return [];
    }
    var parts = cleaned.split(/\s+/);
    var terms = [];
    for (var i = 0; i < parts.length; i++) {
      if (parts[i] && terms.indexOf(parts[i]) === -1) {
        terms.push(parts[i]);
      }
    }
    return terms.slice(0, 8);
  }

  function appendHighlighted(container, snippet, terms) {
    if (!snippet) {
      return;
    }
    var lower = snippet.toLowerCase();
    var cursor = 0;

    while (cursor < snippet.length) {
      var bestIdx = -1;
      var bestLen = 0;
      for (var i = 0; i < terms.length; i++) {
        var found = lower.indexOf(terms[i], cursor);
        if (found !== -1 && (bestIdx === -1 || found < bestIdx || (found === bestIdx && terms[i].length > bestLen))) {
          bestIdx = found;
          bestLen = terms[i].length;
        }
      }
      if (bestIdx === -1) {
        container.appendChild(document.createTextNode(snippet.slice(cursor)));
        break;
      }
      if (bestIdx > cursor) {
        container.appendChild(document.createTextNode(snippet.slice(cursor, bestIdx)));
      }
      var mark = document.createElement("mark");
      mark.textContent = snippet.slice(bestIdx, bestIdx + bestLen);
      container.appendChild(mark);
      cursor = bestIdx + bestLen;
    }
  }

  function buildExcerpt(text, textLower, terms) {
    if (!text) {
      return "";
    }
    var firstPos = -1;
    for (var i = 0; i < terms.length; i++) {
      var pos = textLower.indexOf(terms[i]);
      if (pos !== -1 && (firstPos === -1 || pos < firstPos)) {
        firstPos = pos;
      }
    }
    if (firstPos === -1) {
      return text.length > 135 ? text.slice(0, 132).trim() + "..." : text;
    }
    var start = Math.max(0, firstPos - 42);
    var end = Math.min(text.length, firstPos + 110);
    if (start > 0) {
      var spaceAfter = text.indexOf(" ", start);
      if (spaceAfter !== -1 && spaceAfter < firstPos) {
        start = spaceAfter + 1;
      }
    }
    if (end < text.length) {
      var spaceBefore = text.lastIndexOf(" ", end);
      if (spaceBefore > firstPos) {
        end = spaceBefore;
      }
    }
    var prefix = start > 0 ? "..." : "";
    var suffix = end < text.length ? "..." : "";
    return prefix + text.slice(start, end).trim() + suffix;
  }

  function runSearch(query) {
    var terms = tokenizeQuery(query);
    if (searchClear) {
      searchClear.hidden = terms.length === 0;
    }
    if (!searchResults || !chapterNav) {
      return;
    }

    clearChildren(searchResults);

    if (terms.length === 0) {
      searchResults.hidden = true;
      chapterNav.hidden = false;
      return;
    }

    chapterNav.hidden = true;
    searchResults.hidden = false;

    var matches = [];
    for (var i = 0; i < searchDocs.length; i++) {
      var doc = searchDocs[i];
      var combined = doc.labelLower + " " + doc.sectionLower + " " + doc.textLower;
      var allMatch = true;
      var score = 0;

      for (var t = 0; t < terms.length; t++) {
        var term = terms[t];
        if (combined.indexOf(term) === -1) {
          allMatch = false;
          break;
        }
        if (doc.labelLower.indexOf(term) !== -1) {
          score += 8;
        }
        if (doc.sectionLower.indexOf(term) !== -1) {
          score += 3;
        }
        if (doc.textLower.indexOf(term) !== -1) {
          score += 1;
        }
      }

      if (!allMatch) {
        continue;
      }

      var matchedHeadings = [];
      for (var h = 0; h < doc.headings.length; h++) {
        var heading = doc.headings[h];
        var titleHit = false;
        var bodyHit = false;
        for (var u = 0; u < terms.length; u++) {
          if (heading.lower.indexOf(terms[u]) !== -1) {
            titleHit = true;
          } else if (heading.bodyLower.indexOf(terms[u]) !== -1) {
            bodyHit = true;
          }
        }
        if (titleHit) {
          matchedHeadings.push(heading);
          score += 4;
        } else if (bodyHit) {
          matchedHeadings.push(heading);
        }
      }

      matches.push({
        doc: doc,
        score: score,
        headings: matchedHeadings.slice(0, 4)
      });
    }

    matches.sort(function (a, b) {
      return b.score - a.score;
    });

    var summary = document.createElement("p");
    summary.className = "search-summary";
    summary.textContent =
      matches.length === 1
        ? "1 matching chapter"
        : matches.length + " matching chapters";
    searchResults.appendChild(summary);

    if (matches.length === 0) {
      var empty = document.createElement("p");
      empty.className = "search-empty";
      empty.textContent = "No chapters match that search.";
      searchResults.appendChild(empty);
      announce("No chapters match that search.");
      return;
    }

    for (var m = 0; m < matches.length; m++) {
      var entry = matches[m];
      var card = document.createElement("article");
      card.className = "result-card";

      var titleLink = document.createElement("a");
      titleLink.className = "result-title-link";
      titleLink.href = "#" + entry.doc.id;
      titleLink.textContent = entry.doc.label;
      card.appendChild(titleLink);

      var secSpan = document.createElement("span");
      secSpan.className = "result-section";
      secSpan.textContent = entry.doc.section;
      card.appendChild(secSpan);

      var excerpt = buildExcerpt(entry.doc.text, entry.doc.textLower, terms);
      if (excerpt) {
        var p = document.createElement("p");
        p.className = "result-excerpt";
        appendHighlighted(p, excerpt, terms);
        card.appendChild(p);
      }

      if (entry.headings.length > 0) {
        var ul = document.createElement("ul");
        ul.className = "result-headings";
        for (var k = 0; k < entry.headings.length; k++) {
          var hItem = document.createElement("li");
          var hLink = document.createElement("a");
          hLink.className = "result-heading-link";
          hLink.href = "#" + entry.headings[k].id;
          hLink.textContent = entry.headings[k].text;
          hItem.appendChild(hLink);
          ul.appendChild(hItem);
        }
        card.appendChild(ul);
      }

      searchResults.appendChild(card);
    }

    announce(summary.textContent);
  }

  if (searchInput) {
    searchInput.addEventListener("input", function () {
      runSearch(searchInput.value);
    });
  }

  if (searchClear) {
    searchClear.addEventListener("click", function () {
      if (searchInput) {
        searchInput.value = "";
        runSearch("");
        searchInput.focus();
      }
    });
  }

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      if (sidebar && sidebar.classList.contains("is-open")) {
        closeDrawer(true);
        return;
      }
      if (searchInput && document.activeElement === searchInput && searchInput.value) {
        searchInput.value = "";
        runSearch("");
      }
      return;
    }

    if (
      event.key === "/" &&
      !event.ctrlKey &&
      !event.metaKey &&
      !event.altKey &&
      document.activeElement !== searchInput &&
      !(document.activeElement && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName))
    ) {
      event.preventDefault();
      if (window.innerWidth <= 860) {
        openDrawer();
      } else if (searchInput) {
        searchInput.focus();
        searchInput.select();
      }
    }
  });

  showLocation(window.location.hash, { moveFocus: false, announce: false });
})();
