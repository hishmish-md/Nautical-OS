(() => {
  "use strict";

  const byId = (id) => document.getElementById(id);
  const root = document.documentElement;
  const slides = Array.from(document.querySelectorAll(".slide"));
  const rail = byId("thumbnails");
  const chapters = byId("chapters");
  const previous = byId("previous");
  const next = byId("next");
  const viewer = byId("viewer");
  const canvas = byId("canvas");
  const zoom = byId("zoom");
  const keys = byId("keys");
  const scheme = byId("scheme");
  const heading = (slide) => slide.querySelector("h2");
  const title = (slide) => heading(slide).textContent;
  const full = (slide) => slide.querySelector(".expand");
  const two = (number) => String(number).padStart(2, "0");
  let current = 0;

  // Leave the plain document readable in an older browser.
  if (!slides.length || typeof viewer.showModal !== "function" ||
      typeof canvas.replaceChildren !== "function") return;

  function theme(dark) {
    root.dataset.theme = dark ? "twilight" : "light";
    scheme.setAttribute("aria-pressed", String(dark));
    scheme.title = dark ? "Use the light theme" : "Use the twilight theme";
  }

  theme(window.matchMedia("(prefers-color-scheme: dark)").matches);
  scheme.addEventListener("click", () => theme(root.dataset.theme !== "twilight"));

  function imageOf(slide) {
    const image = slide.querySelector("img").cloneNode(false);
    image.removeAttribute("loading");
    return image;
  }

  function dialogOpen(dialog) {
    root.classList.add("modal");
    dialog.showModal();
  }

  function original(on) {
    canvas.classList.toggle("original", on);
    zoom.setAttribute("aria-pressed", String(on));
    canvas.scrollLeft = 0;
    canvas.scrollTop = 0;
  }

  function fullImage() {
    const slide = slides[current];
    byId("viewer-title").textContent = title(slide);
    canvas.replaceChildren(imageOf(slide));
    original(false);
    dialogOpen(viewer);
  }

  function toggleSize() {
    original(!canvas.classList.contains("original"));
    canvas.focus({preventScroll: true});
  }
  zoom.addEventListener("click", toggleSize);
  canvas.addEventListener("click", toggleSize);
  byId("shortcuts").addEventListener("click", () => dialogOpen(keys));
  for (const dialog of [viewer, keys]) {
    dialog.querySelector(".close").addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => {
      root.classList.remove("modal");
      if (dialog === viewer) canvas.replaceChildren();
    });
    dialog.addEventListener("click", (event) => {
      if (event.target !== dialog) return;
      const box = dialog.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right ||
          event.clientY < box.top || event.clientY > box.bottom) dialog.close();
    });
  }

  // Source strings are plain text, never HTML or selectors.
  const thumbs = slides.map((slide, index) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    const image = imageOf(slide);
    const caption = document.createElement("span");
    const number = document.createElement("b");
    const name = document.createElement("span");
    image.alt = "";
    image.loading = "lazy";
    button.type = "button";
    number.textContent = two(index + 1);
    name.textContent = title(slide);
    caption.append(number, name);
    button.title = title(slide);
    button.setAttribute("aria-label", "Slide " + (index + 1) + " — " + title(slide));
    button.append(image, caption);
    item.append(button);
    rail.append(item);
    button.addEventListener("click", () => choose(index, true));
    full(slide).addEventListener("click", fullImage);
    return button;
  });

  function revealThumb(button) {
    const bounds = rail.getBoundingClientRect();
    const tile = button.getBoundingClientRect();
    if (tile.left < bounds.left + 6) rail.scrollLeft += tile.left - bounds.left - 6;
    else if (tile.right > bounds.right - 6) rail.scrollLeft += tile.right - bounds.right + 6;
  }

  function choose(index, jump = false, announce = true) {
    if (!Number.isInteger(index) || index < 0 || index >= slides.length) return;
    const active = document.activeElement;
    const inSlide = slides[current].contains(active);
    const inRail = rail.contains(active);
    current = index;
    const slide = slides[index];
    slide.querySelector("img").loading = "eager";
    slides.forEach((node, i) => {
      node.hidden = i !== index;
      thumbs[i].tabIndex = i === index ? 0 : -1;
      if (i === index) thumbs[i].setAttribute("aria-current", "step");
      else thumbs[i].removeAttribute("aria-current");
    });
    for (const option of chapters.options) {
      if (Number(option.value) <= index) chapters.value = option.value;
    }
    previous.setAttribute("aria-disabled", String(index === 0));
    next.setAttribute("aria-disabled", String(index === slides.length - 1));
    if (announce) {
      byId("announcement").textContent =
        "Slide " + (index + 1) + " of " + slides.length + ". " +
        slide.querySelector(".chapter").textContent + ". " + title(slide);
    }

    if (jump && slide.getBoundingClientRect().top < 0) {
      heading(slide).focus({preventScroll: true});
      document.querySelector(".controls").scrollIntoView({block: "start"});
    } else if (inRail) {
      thumbs[index].focus({preventScroll: true});
    } else if (inSlide) {
      full(slide).focus({preventScroll: true});
    }
    revealThumb(thumbs[index]);
  }

  previous.addEventListener("click", () => choose(current - 1));
  next.addEventListener("click", () => choose(current + 1));
  chapters.addEventListener("change", () => choose(Number(chapters.value)));
  byId("skip").addEventListener("click", () => heading(slides[current]).focus());

  document.addEventListener("keydown", (event) => {
    if (event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey ||
        event.isComposing || event.target.closest?.("input, textarea, [contenteditable], select")) return;
    const key = event.key.toLowerCase();
    if (keys.open) return;
    if (viewer.open) {
      // Native arrow-key scrolling and Escape remain available inside the dialog.
      if (key === "z" && !event.repeat) {
        event.preventDefault();
        toggleSize();
      }
      return;
    }
    if (event.shiftKey && key !== "?") return;
    switch (key) {
      case "arrowleft": choose(current - 1); break;
      case "arrowright": choose(current + 1); break;
      case "home": choose(0); break;
      case "end": choose(slides.length - 1); break;
      case "?": if (!event.repeat) dialogOpen(keys); break;
      case "f": if (!event.repeat) fullImage(); break;
      default: return;
    }
    event.preventDefault();
  });

  const chapterCount = chapters.options.length;
  byId("chapter-count").textContent = chapterCount + (chapterCount === 1 ? " chapter" : " chapters");
  document.querySelector(".chapters").hidden = chapterCount === 1;
  if (slides.length === 1) {
    document.querySelector(".controls").hidden = true;
    document.querySelector(".browse").hidden = true;
  }
  window.addEventListener("beforeprint", () => {
    for (const slide of slides) slide.querySelector("img").loading = "eager";
  });
  root.classList.add("enhanced");
  choose(0, false, false);
})();
