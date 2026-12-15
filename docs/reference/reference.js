(function () {
  "use strict";

  var root = document.documentElement;
  root.classList.add("enhanced");

  var searchInput = document.getElementById("search-input");
  var resetBtn = document.getElementById("reset-btn");
  var emptyResetBtn = document.getElementById("empty-reset-btn");
  var statusEl = document.getElementById("result-status");
  var emptyEl = document.getElementById("empty-state");
  var emptyQueryEl = document.getElementById("empty-query");
  var jumpDetails = document.getElementById("jump-details");
  var jumpCountEl = document.getElementById("jump-count");
  var prevBtn = document.getElementById("prev-btn");
  var nextBtn = document.getElementById("next-btn");
  var readingPosEl = document.getElementById("reading-position");

  var catLinks = Array.prototype.slice.call(
    document.querySelectorAll(".cat-link[data-category]")
  );
  var sections = Array.prototype.slice.call(
    document.querySelectorAll(".category-section[data-category]")
  );
  var cards = Array.prototype.slice.call(
    document.querySelectorAll(".topic-card[id]")
  );
  var jumpItems = Array.prototype.slice.call(
    document.querySelectorAll(".jump-item[data-topic-id]")
  );

  if (!cards.length) {
    return;
  }

  var jumpById = Object.create(null);
  jumpItems.forEach(function (item) {
    var id = item.getAttribute("data-topic-id") || "";
    var link = item.querySelector(".jump-link");
    jumpById[id] = { item: item, link: link };
  });

  function normalize(text) {
    return (text || "").toLowerCase().replace(/\s+/g, " ").trim();
  }

  var topics = cards.map(function (card) {
    var id = card.id;
    var category = card.getAttribute("data-category") || "";
    var categoryLabel = card.getAttribute("data-category-label") || category;
    var titleEl = card.querySelector(".topic-title");
    var exampleEl = card.querySelector(".meta-example");
    var sourceEl = card.querySelector(".meta-source");
    var bodyEl = card.querySelector(".topic-answer");
    var keywords = card.getAttribute("data-keywords") || "";
    var title = titleEl ? titleEl.textContent : id;
    var haystack = normalize(
      [
        id,
        title,
        sourceEl ? sourceEl.textContent : "",
        exampleEl ? exampleEl.textContent : "",
        bodyEl ? bodyEl.textContent : "",
        keywords,
        categoryLabel
      ].join(" ")
    );
    return {
      id: id,
      title: title,
      category: category,
      card: card,
      jump: jumpById[id] || null,
      haystack: haystack
    };
  });

  var topicById = Object.create(null);
  topics.forEach(function (topic) {
    topicById[topic.id] = topic;
  });

  var activeCategory = "all";
  var activeId = "";
  var visibleTopics = topics.slice();
  var reducedMotion = window.matchMedia
    ? window.matchMedia("(prefers-reduced-motion: reduce)")
    : { matches: false };
  var narrowViewport = window.matchMedia
    ? window.matchMedia("(max-width: 62rem)")
    : { matches: false };

  if (jumpDetails && narrowViewport.matches) {
    jumpDetails.open = false;
  }

  function tokenize(query) {
    var clean = normalize(query);
    if (!clean) {
      return [];
    }
    return clean.split(" ");
  }

  function updateCategoryButtons() {
    catLinks.forEach(function (link) {
      var cat = link.getAttribute("data-category") || "all";
      if (cat === activeCategory) {
        link.setAttribute("aria-current", "true");
      } else {
        link.removeAttribute("aria-current");
      }
    });
  }

  function updateReadingBar() {
    var total = visibleTopics.length;
    if (!total) {
      prevBtn.disabled = true;
      nextBtn.disabled = true;
      readingPosEl.textContent = "No matching topics";
      return;
    }

    var idx = -1;
    for (var i = 0; i < total; i += 1) {
      if (visibleTopics[i].id === activeId) {
        idx = i;
        break;
      }
    }

    if (idx === -1) {
      prevBtn.disabled = true;
      nextBtn.disabled = total < 2;
      nextBtn.setAttribute("aria-label", total > 1 ? "Next topic: " + visibleTopics[1].title : "Next topic");
      prevBtn.setAttribute("aria-label", "Previous topic");
      readingPosEl.textContent =
        total === 1 ? "1 topic in view" : total + " topics in view";
      return;
    }

    prevBtn.disabled = idx <= 0;
    nextBtn.disabled = idx >= total - 1;
    prevBtn.setAttribute(
      "aria-label",
      idx > 0 ? "Previous topic: " + visibleTopics[idx - 1].title : "Previous topic"
    );
    nextBtn.setAttribute(
      "aria-label",
      idx < total - 1 ? "Next topic: " + visibleTopics[idx + 1].title : "Next topic"
    );

    readingPosEl.textContent =
      (idx + 1) + " of " + total + " · " + visibleTopics[idx].title;
  }

  function setActiveTopic(id, options) {
    var opts = options || {};
    activeId = id && topicById[id] ? id : "";

    topics.forEach(function (topic) {
      var isCurrent = topic.id === activeId;
      if (isCurrent) {
        topic.card.setAttribute("data-active", "true");
      } else {
        topic.card.removeAttribute("data-active");
      }
      if (topic.jump && topic.jump.link) {
        if (isCurrent) {
          topic.jump.link.setAttribute("aria-current", "location");
        } else {
          topic.jump.link.removeAttribute("aria-current");
        }
      }
    });

    updateReadingBar();

    if (activeId && opts.scroll) {
      var target = topicById[activeId].card;
      target.scrollIntoView({
        behavior: reducedMotion.matches ? "auto" : "smooth",
        block: "start"
      });
    }
    if (activeId && opts.focus) {
      var cardEl = topicById[activeId].card;
      cardEl.focus({ preventScroll: true });
    }
  }

  function pushTopicHash(id) {
    var hash = "#" + id;
    if (window.location.hash === hash) {
      return;
    }
    try {
      window.history.pushState(null, "", hash);
    } catch (_err) {
      window.location.hash = id;
    }
  }

  function clearHash() {
    if (!window.location.hash) {
      return;
    }
    try {
      window.history.pushState(null, "", window.location.pathname + window.location.search);
    } catch (_err) {
      window.location.hash = "";
    }
  }

  function applyFilters() {
    var rawQuery = searchInput ? searchInput.value : "";
    var terms = tokenize(rawQuery);
    var sectionCounts = Object.create(null);
    visibleTopics = [];

    topics.forEach(function (topic) {
      var catMatch = activeCategory === "all" || topic.category === activeCategory;
      var textMatch = true;
      for (var i = 0; i < terms.length; i += 1) {
        if (topic.haystack.indexOf(terms[i]) === -1) {
          textMatch = false;
          break;
        }
      }
      var show = catMatch && textMatch;
      topic.card.hidden = !show;
      if (topic.jump) {
        topic.jump.item.hidden = !show;
      }
      if (show) {
        visibleTopics.push(topic);
        sectionCounts[topic.category] = (sectionCounts[topic.category] || 0) + 1;
      }
    });

    sections.forEach(function (section) {
      var cat = section.getAttribute("data-category") || "";
      section.hidden = !sectionCounts[cat];
      var count = sectionCounts[cat] || 0;
      section.querySelector(".category-file").textContent =
        count === 1 ? "1 topic" : count + " topics";
    });

    var shown = visibleTopics.length;
    var total = topics.length;
    var hasFilter = activeCategory !== "all" || terms.length > 0;

    if (resetBtn) {
      resetBtn.hidden = !hasFilter;
    }
    if (jumpCountEl) {
      jumpCountEl.textContent = String(shown);
    }
    if (statusEl) {
      if (shown === total) {
        statusEl.textContent = total + " topics";
      } else {
        statusEl.textContent = shown + " of " + total + " topics";
      }
    }
    if (emptyEl) {
      emptyEl.hidden = shown > 0;
      if (shown === 0 && emptyQueryEl) {
        emptyQueryEl.textContent = rawQuery.trim()
          ? 'No topics match "' + rawQuery.trim() + '".'
          : "No topics match this filter.";
      }
    }

    if (activeId) {
      var stillVisible = visibleTopics.some(function (t) {
        return t.id === activeId;
      });
      if (!stillVisible) {
        setActiveTopic("", { scroll: false, focus: false });
      } else {
        updateReadingBar();
      }
    } else {
      updateReadingBar();
    }
  }

  function resetFilters(focusSearch) {
    activeCategory = "all";
    if (searchInput) {
      searchInput.value = "";
    }
    updateCategoryButtons();
    applyFilters();
    if (focusSearch && searchInput) {
      searchInput.focus();
    }
  }

  function navigateToTopic(id, pushHistory, focusCard) {
    var topic = topicById[id];
    if (!topic) {
      return;
    }
    var hidden = topic.card.hidden;
    if (hidden) {
      activeCategory = "all";
      if (searchInput) {
        searchInput.value = "";
      }
      updateCategoryButtons();
      applyFilters();
    }
    if (pushHistory) {
      pushTopicHash(id);
    }
    setActiveTopic(id, { scroll: true, focus: Boolean(focusCard) });
  }

  function stepTopic(delta) {
    if (!visibleTopics.length) {
      return;
    }
    var idx = -1;
    for (var i = 0; i < visibleTopics.length; i += 1) {
      if (visibleTopics[i].id === activeId) {
        idx = i;
        break;
      }
    }
    var nextIdx;
    if (idx === -1) {
      nextIdx = delta > 0 ? 1 : -1;
    } else {
      nextIdx = idx + delta;
    }
    if (nextIdx < 0 || nextIdx >= visibleTopics.length) {
      return;
    }
    navigateToTopic(visibleTopics[nextIdx].id, true, false);
  }

  function syncFromHash() {
    var hash = window.location.hash ? window.location.hash.slice(1) : "";
    if (!hash) {
      setActiveTopic("", { scroll: false, focus: false });
      return;
    }
    var decoded = hash;
    try {
      decoded = decodeURIComponent(hash);
    } catch (_err) {
      decoded = hash;
    }
    if (topicById[decoded]) {
      navigateToTopic(decoded, false, false);
    }
  }

  if (searchInput) {
    searchInput.addEventListener("input", applyFilters);
    searchInput.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        if (searchInput.value) {
          searchInput.value = "";
          applyFilters();
        } else {
          searchInput.blur();
        }
      }
    });
  }

  if (resetBtn) {
    resetBtn.addEventListener("click", function () {
      resetFilters(true);
    });
  }

  if (emptyResetBtn) {
    emptyResetBtn.addEventListener("click", function () {
      resetFilters(true);
    });
  }

  catLinks.forEach(function (link) {
    link.addEventListener("click", function (event) {
      event.preventDefault();
      var nextCat = link.getAttribute("data-category") || "all";
      activeCategory = nextCat;
      updateCategoryButtons();
      applyFilters();
      if (activeCategory === "all") {
        clearHash();
      }
    });
  });

  jumpItems.forEach(function (item) {
    var link = item.querySelector(".jump-link");
    if (!link) {
      return;
    }
    link.addEventListener("click", function (event) {
      var id = item.getAttribute("data-topic-id") || "";
      if (!topicById[id]) {
        return;
      }
      event.preventDefault();
      navigateToTopic(id, true, true);
      if (jumpDetails && narrowViewport.matches) {
        jumpDetails.open = false;
      }
    });
  });

  cards.forEach(function (card) {
    card.addEventListener("click", function (event) {
      var anchor = event.target.closest ? event.target.closest("a[href^='#']") : null;
      if (anchor) {
        var targetId = anchor.getAttribute("href").slice(1);
        if (topicById[targetId]) {
          event.preventDefault();
          navigateToTopic(targetId, true, false);
          return;
        }
      }
      setActiveTopic(card.id, { scroll: false, focus: false });
    });
  });

  if (prevBtn) {
    prevBtn.addEventListener("click", function () {
      stepTopic(-1);
    });
  }

  if (nextBtn) {
    nextBtn.addEventListener("click", function () {
      stepTopic(1);
    });
  }

  document.addEventListener("keydown", function (event) {
    if (event.metaKey || event.ctrlKey || event.altKey) {
      return;
    }
    var tag = event.target && event.target.tagName ? event.target.tagName.toLowerCase() : "";
    var inField = tag === "input" || tag === "textarea" || tag === "select";

    if (event.key === "/" && !inField && searchInput) {
      event.preventDefault();
      searchInput.focus();
      searchInput.select();
    } else if (event.key === "[" && !inField) {
      event.preventDefault();
      stepTopic(-1);
    } else if (event.key === "]" && !inField) {
      event.preventDefault();
      stepTopic(1);
    }
  });

  window.addEventListener("hashchange", syncFromHash);
  window.addEventListener("popstate", syncFromHash);

  updateCategoryButtons();
  applyFilters();
  syncFromHash();
})();
