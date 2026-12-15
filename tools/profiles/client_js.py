"""Client-side JavaScript for the offline Nautical build profile configurator.

All DOM updates use createElement, textContent, and replaceChildren. No raw
data is ever written to innerHTML. No browser storage, network calls, or
automatic clipboard operations are used.
"""

from __future__ import annotations

CLIENT_JS = r"""
(function () {
  "use strict";

  const dataNode = document.getElementById("nautical-profile-data");
  if (!dataNode) {
    return;
  }
  const MODEL = JSON.parse(dataNode.textContent || "{}");

  const state = {
    profileId: MODEL.default_profile,
    extraOmit: new Set(),
    pkgQuery: "",
    pkgSourceFilter: "all",
    compareLeft: "current",
    compareRight: MODEL.profile_order.includes("no-assistant")
      ? "no-assistant"
      : MODEL.profile_order[0],
    newProfileId: (MODEL.suggested_new_ids && MODEL.suggested_new_ids[0]) || "trial-local",
    theme: window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches
      ? "twilight"
      : "light"
  };

  function el(tag, attrs, text) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v === null || v === undefined || v === false) {
          continue;
        }
        if (k === "className") {
          node.className = v;
        } else if (v === true) {
          node.setAttribute(k, "");
        } else {
          node.setAttribute(k, String(v));
        }
      }
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function pill(text, kind) {
    const cls = kind ? "pill pill-" + kind : "pill";
    return el("span", { className: cls }, text);
  }

  function computeClosure(profileId, extraOmitSet) {
    const profile = MODEL.profiles[profileId];
    const baseDeclared = new Set(profile.declared_omit);
    const explicit = new Set(baseDeclared);
    for (const key of extraOmitSet) {
      if (MODEL.components[key] && !MODEL.components[key].pinned) {
        explicit.add(key);
      }
    }

    const absent = new Set(explicit);
    const cascadeReasons = {};
    let changed = true;
    while (changed) {
      changed = false;
      for (const key of MODEL.module_order) {
        if (absent.has(key)) {
          continue;
        }
        const comp = MODEL.components[key];
        const missingDeps = comp.local_depends.filter((d) => absent.has(d));
        if (missingDeps.length > 0) {
          absent.add(key);
          changed = true;
          const causes = missingDeps.map((dep) => {
            if (explicit.has(dep)) {
              return dep;
            }
            const root = cascadeReasons[dep] ? cascadeReasons[dep].roots : [dep];
            return dep + " (via " + root.join(", ") + ")";
          });
          const roots = [];
          for (const dep of missingDeps) {
            if (explicit.has(dep)) {
              if (!roots.includes(dep)) {
                roots.push(dep);
              }
            } else if (cascadeReasons[dep]) {
              for (const r of cascadeReasons[dep].roots) {
                if (!roots.includes(r)) {
                  roots.push(r);
                }
              }
            }
          }
          cascadeReasons[key] = {
            direct: missingDeps,
            roots: roots,
            text: "Dropped because required dependency is omitted: " + causes.join(", ")
          };
        }
      }
    }

    const activeModules = MODEL.module_order.filter((k) => !absent.has(k));
    const activeSet = new Set(activeModules);
    const packages = activeModules.map((k) => MODEL.components[k].name);
    const compile = activeModules.filter((k) => MODEL.components[k].compile);
    const programSet = new Set();
    for (const k of activeModules) {
      for (const p of MODEL.components[k].programs) {
        programSet.add(p);
      }
    }
    const programs = Array.from(programSet).sort();

    // Build package provenance map across base files, preserved groups, and active components.
    const provenance = {};
    function addSource(pkg, sourceTag, sourceLabel) {
      if (!provenance[pkg]) {
        provenance[pkg] = [];
      }
      if (!provenance[pkg].some((x) => x.tag === sourceTag)) {
        provenance[pkg].push({ tag: sourceTag, label: sourceLabel });
      }
    }

    for (const srcId of Object.keys(MODEL.base_sources)) {
      const src = MODEL.base_sources[srcId];
      for (const pkg of src.packages) {
        addSource(pkg, "base:" + srcId, src.path);
      }
    }
    for (const grp of profile.groups) {
      const gsrc = MODEL.group_sources[grp];
      for (const pkg of gsrc.packages) {
        addSource(pkg, "group:" + grp, "group " + grp + " (" + gsrc.path + ")");
      }
    }
    for (const k of activeModules) {
      for (const pkg of MODEL.components[k].arch_depends) {
        addSource(pkg, "comp:" + k, "component " + k);
      }
    }

    const requested = Object.keys(provenance).sort();
    return {
      profileId: profileId,
      groups: profile.groups.slice(),
      explicitOmit: MODEL.module_order.filter((k) => explicit.has(k)),
      extraOmit: MODEL.module_order.filter((k) => extraOmitSet.has(k) && !baseDeclared.has(k)),
      absent: MODEL.module_order.filter((k) => absent.has(k)),
      activeModules: activeModules,
      activeSet: activeSet,
      cascadeReasons: cascadeReasons,
      packages: packages,
      compile: compile,
      programs: programs,
      requested: requested,
      provenance: provenance,
      completeSupported: activeSet.has("runtime")
    };
  }

  function applyTheme() {
    document.documentElement.setAttribute("data-theme", state.theme);
    const btn = document.getElementById("theme-toggle");
    if (btn) {
      const nextLabel = state.theme === "twilight" ? "Switch to Light theme" : "Switch to Nautical Twilight";
      btn.setAttribute("aria-label", nextLabel);
      const labelSpan = btn.querySelector(".theme-label");
      if (labelSpan) {
        labelSpan.textContent = state.theme === "twilight" ? "Light theme" : "Nautical Twilight";
      }
    }
  }

  function renderProfileCards() {
    const container = document.getElementById("profile-cards");
    container.replaceChildren();
    for (const pid of MODEL.profile_order) {
      const prof = MODEL.profiles[pid];
      const m = prof.manifest;
      const isSelected = pid === state.profileId;
      const btn = el("button", {
        type: "button",
        className: "profile-card",
        "aria-pressed": isSelected ? "true" : "false"
      });
      btn.addEventListener("click", function () {
        state.profileId = pid;
        state.extraOmit.clear();
        state.pkgSourceFilter = "all";
        renderAll();
      });

      const head = el("div", { className: "profile-card-head" });
      head.appendChild(el("span", { className: "profile-name" }, pid));
      head.appendChild(
        isSelected
          ? pill("Selected", "accent")
          : pill(prof.complete_supported ? "Desktop + Complete" : "Desktop only", "")
      );
      btn.appendChild(head);
      btn.appendChild(el("p", { className: "profile-desc" }, prof.summary));

      const meta = el("div", { className: "profile-meta" });
      meta.appendChild(pill(m.modules.length + " modules", ""));
      meta.appendChild(pill(m.compile.length + " compiled", ""));
      meta.appendChild(pill(m.requested.length + " direct Arch pkgs", ""));
      meta.appendChild(pill(prof.groups.length + " groups", ""));
      btn.appendChild(meta);
      container.appendChild(btn);
    }
  }

  function renderSummary(baseState, currentState) {
    const profile = MODEL.profiles[state.profileId];
    const baseManifest = profile.manifest;
    const isModified = currentState.extraOmit.length > 0;

    const resetBtn = document.getElementById("reset-omissions");
    resetBtn.disabled = !isModified;

    const statusBadge = document.getElementById("working-status-badge");
    statusBadge.replaceChildren();
    if (isModified) {
      statusBadge.appendChild(
        pill(
          "Exploratory preview: " + currentState.extraOmit.length + " extra omission(s) — untested",
          "warn"
        )
      );
    } else {
      statusBadge.appendChild(pill("Unmodified checked-in profile: " + state.profileId, "ok"));
    }

    const stats = document.getElementById("summary-stats");
    stats.replaceChildren();

    function addStat(label, value, sub) {
      const box = el("div", { className: "stat-box" });
      box.appendChild(el("div", { className: "stat-label" }, label));
      box.appendChild(el("div", { className: "stat-value" }, value));
      box.appendChild(el("div", { className: "stat-sub" }, sub));
      stats.appendChild(box);
    }

    const modDelta = currentState.activeModules.length - baseState.activeModules.length;
    addStat(
      "Active modules",
      currentState.activeModules.length + " / " + MODEL.module_order.length,
      modDelta === 0 ? "Matches base profile" : modDelta + " vs " + state.profileId
    );

    const compDelta = currentState.compile.length - baseState.compile.length;
    addStat(
      "Compile units",
      String(currentState.compile.length),
      currentState.compile.length > 0
        ? currentState.compile.join(", ") + (compDelta !== 0 ? " (" + compDelta + " vs base)" : "")
        : "None (no Rust build units)"
    );

    const reqDelta = currentState.requested.length - baseState.requested.length;
    addStat(
      "Direct Arch requests",
      String(currentState.requested.length),
      (reqDelta === 0 ? "Unchanged vs base. " : reqDelta + " vs base. ") +
        "Direct requests only, not transitive count or image size."
    );

    const sameRequested =
      currentState.requested.length === baseManifest.requested.length &&
      currentState.requested.every((p, i) => p === baseManifest.requested[i]);

    addStat(
      "Template fingerprint",
      sameRequested ? baseManifest.template : "Changed",
      sameRequested
        ? (isModified
            ? "Direct requests unchanged from " + state.profileId + " (" + baseManifest.template + ")"
            : "Unmodified " + state.profileId + " SHA-256 prefix")
        : "Base is " + baseManifest.template + ". Run catalog.py template to verify new hash."
    );

    addStat(
      "Image editions",
      currentState.completeSupported ? "Desktop + Complete" : "Desktop only",
      currentState.completeSupported
        ? "Model runtime present. Complete image allowed."
        : "Model runtime omitted. Complete image rejected by catalog.py --complete."
    );

    // Groups and group-retention explanation.
    const groupBar = document.getElementById("active-groups-bar");
    groupBar.replaceChildren();
    const row = el("div", { className: "chip-row" });
    row.appendChild(el("strong", { className: "muted" }, "Profile package groups (preserved under --omit): "));
    if (profile.groups.length === 0) {
      row.appendChild(pill("None", ""));
    } else {
      for (const grp of profile.groups) {
        const gsrc = MODEL.group_sources[grp];
        row.appendChild(pill(grp + " (" + gsrc.packages.length + " pkgs)", "accent"));
      }
    }
    groupBar.appendChild(row);

    // Explain when a package group remains present even if a linked component is omitted.
    const retainedNotes = [];
    for (const omittedKey of currentState.absent) {
      const comp = MODEL.components[omittedKey];
      const activeLinked = comp.linked_groups.filter((g) => profile.groups.includes(g));
      if (activeLinked.length > 0) {
        const keptPkgs = [];
        for (const g of activeLinked) {
          for (const p of MODEL.group_sources[g].packages) {
            if (!keptPkgs.includes(p)) {
              keptPkgs.push(p);
            }
          }
        }
        retainedNotes.push(
          omittedKey +
            " is omitted, but group " +
            activeLinked.join(", ") +
            " remains active under --omit and keeps: " +
            keptPkgs.join(", ")
        );
      }
    }

    const groupNotice = document.getElementById("group-retention-notice");
    groupNotice.replaceChildren();
    if (retainedNotes.length > 0) {
      const box = el("div", { className: "notice notice-warn", role: "status" });
      box.appendChild(
        el(
          "strong",
          null,
          "Preserved package groups remain active under --omit"
        )
      );
      const list = el("ul", { className: "compact-list" });
      for (const note of retainedNotes) {
        list.appendChild(el("li", null, note));
      }
      box.appendChild(list);
      box.appendChild(
        el(
          "p",
          { className: "muted" },
          "To drop those external Arch packages too, create a new profile in config/profiles.toml with a trimmed groups list."
        )
      );
      groupNotice.appendChild(box);
    }
  }

  function renderComponents(baseState, currentState) {
    const container = document.getElementById("components-list");
    container.replaceChildren();
    const profile = MODEL.profiles[state.profileId];
    const baseAbsent = new Set(baseState.absent);

    for (const key of MODEL.module_order) {
      const comp = MODEL.components[key];
      const isPinned = comp.pinned;
      const isBaseOmitted = baseAbsent.has(key);
      const isExtraOmitted = state.extraOmit.has(key);
      const cascade = currentState.cascadeReasons[key];
      const isActive = currentState.activeSet.has(key);

      let rowClass = "component-row";
      if (isPinned) {
        rowClass += " state-pinned";
      } else if (isBaseOmitted) {
        rowClass += " state-base-omitted";
      } else if (isExtraOmitted) {
        rowClass += " state-omitted";
      } else if (cascade) {
        rowClass += " state-cascaded";
      }

      const row = el("div", { className: rowClass });
      const checkId = "comp-toggle-" + key;
      const descId = "comp-status-" + key;

      const checkbox = el("input", {
        type: "checkbox",
        id: checkId,
        className: "comp-check",
        checked: isActive,
        disabled: isPinned || isBaseOmitted || Boolean(cascade && !isExtraOmitted),
        "aria-describedby": descId
      });

      if (!isPinned && !isBaseOmitted && !(cascade && !isExtraOmitted)) {
        checkbox.addEventListener("change", function () {
          if (checkbox.checked) {
            state.extraOmit.delete(key);
          } else {
            state.extraOmit.add(key);
          }
          renderAll();
        });
      }

      row.appendChild(checkbox);

      const body = el("div", null);
      const head = el("div", { className: "comp-head" });
      const label = el("label", { for: checkId, className: "comp-title" }, key);
      head.appendChild(label);
      head.appendChild(el("span", { className: "comp-pkg" }, "(" + comp.name + ")"));

      if (isPinned) {
        head.appendChild(pill("Pinned core", "accent"));
      } else if (isBaseOmitted) {
        head.appendChild(pill("Omitted by " + state.profileId, ""));
      } else if (isExtraOmitted) {
        head.appendChild(pill("Omitted in preview", "warn"));
      } else if (cascade) {
        head.appendChild(pill("Dropped by dependency", "danger"));
      } else {
        head.appendChild(pill("Included", "ok"));
      }

      if (comp.compile) {
        head.appendChild(pill("Compiled unit", ""));
      }
      body.appendChild(head);
      body.appendChild(el("p", { className: "comp-desc" }, comp.description));

      const details = el("div", { className: "comp-details", id: descId });
      if (comp.local_depends.length > 0) {
        details.appendChild(el("span", null, "Requires: " + comp.local_depends.join(", ")));
      }
      if (comp.transitive_dependants.length > 0) {
        details.appendChild(
          el("span", null, "Omitting also drops: " + comp.transitive_dependants.join(", "))
        );
      }
      if (comp.programs.length > 0) {
        details.appendChild(el("span", null, "Programs: " + comp.programs.join(", ")));
      }
      details.appendChild(
        el(
          "span",
          null,
          "Direct Arch deps: " + (comp.arch_depends.length > 0 ? comp.arch_depends.join(", ") : "none")
        )
      );
      body.appendChild(details);

      if (cascade) {
        body.appendChild(el("div", { className: "comp-reason" }, cascade.text));
      } else if (isBaseOmitted && !profile.declared_omit.includes(key)) {
        body.appendChild(
          el(
            "div",
            { className: "comp-reason" },
            "Dropped automatically in " + state.profileId + " because a required dependency is omitted."
          )
        );
      }

      if (comp.risk && comp.risk.text) {
        const riskCls = "comp-risk risk-" + comp.risk.level;
        body.appendChild(el("div", { className: riskCls }, comp.risk.text));
      }

      row.appendChild(body);
      container.appendChild(row);
    }
  }

  function renderDiff(baseState, currentState) {
    const container = document.getElementById("diff-panel");
    container.replaceChildren();

    const droppedModules = baseState.activeModules.filter((k) => !currentState.activeSet.has(k));
    const droppedCompile = baseState.compile.filter((k) => !currentState.compile.includes(k));
    const droppedPrograms = baseState.programs.filter((p) => !currentState.programs.includes(p));
    const currentReqSet = new Set(currentState.requested);
    const removedPackages = baseState.requested.filter((p) => !currentReqSet.has(p));

    if (droppedModules.length === 0) {
      const box = el("div", { className: "notice notice-ok" });
      box.appendChild(el("strong", null, "No differences from " + state.profileId));
      box.appendChild(
        el(
          "span",
          null,
          "Uncheck any optional component above to preview dependency propagation and direct Arch package changes."
        )
      );
      container.appendChild(box);
      return;
    }

    const warn = el("div", { className: "notice notice-warn" });
    warn.appendChild(
      el("strong", null, "Custom omission preview vs " + state.profileId + " (untested)")
    );
    warn.appendChild(
      el(
        "span",
        null,
        "Arbitrary component combinations are not verified release images and are not guaranteed to boot. Validate in an isolated VM before adopting."
      )
    );
    container.appendChild(warn);

    const grid = el("div", { className: "diff-grid" });

    // Dropped modules box
    const modBox = el("div", { className: "diff-box" });
    modBox.appendChild(el("h3", null, "Dropped components (" + droppedModules.length + ")"));
    const modList = el("ul", { className: "compact-list" });
    for (const k of droppedModules) {
      const comp = MODEL.components[k];
      const why = currentState.cascadeReasons[k]
        ? currentState.cascadeReasons[k].text
        : "Explicitly omitted in preview";
      modList.appendChild(el("li", null, k + " (" + comp.name + ") — " + why));
    }
    modBox.appendChild(modList);
    grid.appendChild(modBox);

    // Dropped compile units and programs
    const progBox = el("div", { className: "diff-box" });
    progBox.appendChild(
      el(
        "h3",
        null,
        "Dropped compile units (" + droppedCompile.length + ") and programs (" + droppedPrograms.length + ")"
      )
    );
    progBox.appendChild(
      el(
        "p",
        { className: "muted" },
        "Compile units removed: " + (droppedCompile.length > 0 ? droppedCompile.join(", ") : "none")
      )
    );
    progBox.appendChild(
      el(
        "p",
        { className: "muted" },
        "Programs removed: " + (droppedPrograms.length > 0 ? droppedPrograms.join(", ") : "none")
      )
    );
    grid.appendChild(progBox);

    // Removed Arch requests
    const pkgBox = el("div", { className: "diff-box" });
    pkgBox.appendChild(
      el("h3", null, "Removed direct Arch package requests (" + removedPackages.length + ")")
    );
    if (removedPackages.length === 0) {
      pkgBox.appendChild(
        el(
          "p",
          { className: "muted" },
          "Zero direct Arch package requests were removed. Remaining components, base files, or preserved profile groups still request those packages."
        )
      );
    } else {
      const pkgList = el("ul", { className: "compact-list mono" });
      for (const p of removedPackages) {
        pkgList.appendChild(el("li", null, p));
      }
      pkgBox.appendChild(pkgList);
    }
    grid.appendChild(pkgBox);

    container.appendChild(grid);
  }

  function renderPackageExplorer(baseState, currentState) {
    const select = document.getElementById("pkg-source-filter");
    const previousValue = state.pkgSourceFilter;
    select.replaceChildren();

    const options = [
      ["all", "All active direct requests (" + currentState.requested.length + ")"],
      ["removed", "Removed vs " + state.profileId],
      ["base:base", "Base system (config/packages/base.txt)"],
      ["base:target", "Target hardware and utilities (config/packages/target.txt)"],
      ["base:desktop-list", "Desktop environment (desktop/packages.txt)"],
      ["comp-only", "Active component-only dependencies"]
    ];
    for (const grp of currentState.groups) {
      options.push(["group:" + grp, "Group: " + grp + " (" + MODEL.group_sources[grp].purpose + ")"]);
    }
    for (const [val, lbl] of options) {
      const opt = el("option", { value: val }, lbl);
      if (val === previousValue) {
        opt.selected = true;
      }
      select.appendChild(opt);
    }
    if (!options.some(([v]) => v === previousValue)) {
      state.pkgSourceFilter = "all";
    }

    const query = state.pkgQuery.trim().toLowerCase();
    const currentReqSet = new Set(currentState.requested);
    const removedList = baseState.requested.filter((p) => !currentReqSet.has(p));

    const rows = [];
    if (state.pkgSourceFilter === "removed") {
      for (const pkg of removedList) {
        const baseSources = baseState.provenance[pkg] || [];
        const srcText = baseSources.map((s) => s.label).join(", ");
        rows.push({
          pkg: pkg,
          status: "Removed vs base",
          statusKind: "warn",
          sources: "Previously via: " + srcText
        });
      }
    } else {
      for (const pkg of currentState.requested) {
        const sources = currentState.provenance[pkg] || [];
        if (state.pkgSourceFilter === "comp-only") {
          if (!sources.every((s) => s.tag.startsWith("comp:"))) {
            continue;
          }
        } else if (state.pkgSourceFilter !== "all") {
          if (!sources.some((s) => s.tag === state.pkgSourceFilter)) {
            continue;
          }
        }
        const srcText = sources.map((s) => s.label).join(", ");
        rows.push({
          pkg: pkg,
          status: "Active",
          statusKind: "ok",
          sources: srcText
        });
      }
    }

    const filtered = query
      ? rows.filter(
          (r) =>
            r.pkg.toLowerCase().includes(query) || r.sources.toLowerCase().includes(query)
        )
      : rows;

    const countEl = document.getElementById("pkg-match-count");
    countEl.textContent =
      "Showing " + filtered.length + " of " + rows.length + " direct Arch package request(s).";

    const tbody = document.getElementById("pkg-table-body");
    tbody.replaceChildren();
    if (filtered.length === 0) {
      const tr = el("tr", null);
      const td = el("td", { colspan: "3", className: "muted" }, "No matching direct package requests.");
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }

    for (const item of filtered) {
      const tr = el("tr", null);
      tr.appendChild(el("td", { className: "mono" }, item.pkg));
      const statusTd = el("td", null);
      statusTd.appendChild(pill(item.status, item.statusKind));
      tr.appendChild(statusTd);
      tr.appendChild(el("td", null, item.sources));
      tbody.appendChild(tr);
    }
  }

  function resolveComparisonSide(sideId, currentState) {
    if (sideId === "current") {
      const label =
        currentState.extraOmit.length > 0
          ? "Current preview (" + state.profileId + " + " + currentState.extraOmit.length + " omit)"
          : "Current selection (" + state.profileId + ")";
      const baseTemplate = MODEL.profiles[state.profileId].manifest.template;
      const baseReq = MODEL.profiles[state.profileId].manifest.requested;
      const unchanged =
        currentState.requested.length === baseReq.length &&
        currentState.requested.every((p, i) => p === baseReq[i]);
      return {
        label: label,
        modules: currentState.activeModules,
        compile: currentState.compile,
        groups: currentState.groups,
        requested: currentState.requested,
        completeSupported: currentState.completeSupported,
        template: unchanged ? baseTemplate : "Modified (unverified)"
      };
    }
    const prof = MODEL.profiles[sideId];
    return {
      label: sideId,
      modules: prof.manifest.modules,
      compile: prof.manifest.compile,
      groups: prof.groups,
      requested: prof.manifest.requested,
      completeSupported: prof.complete_supported,
      template: prof.manifest.template
    };
  }

  function renderComparison(currentState) {
    const leftSel = document.getElementById("compare-left");
    const rightSel = document.getElementById("compare-right");

    const choices = [["current", "Current working selection"]].concat(
      MODEL.profile_order.map((pid) => [pid, "Checked-in: " + pid])
    );

    function fillSelect(sel, currentVal) {
      sel.replaceChildren();
      for (const [val, lbl] of choices) {
        const opt = el("option", { value: val }, lbl);
        if (val === currentVal) {
          opt.selected = true;
        }
        sel.appendChild(opt);
      }
    }

    fillSelect(leftSel, state.compareLeft);
    fillSelect(rightSel, state.compareRight);

    const left = resolveComparisonSide(state.compareLeft, currentState);
    const right = resolveComparisonSide(state.compareRight, currentState);

    document.getElementById("compare-head-left").textContent = left.label;
    document.getElementById("compare-head-right").textContent = right.label;

    const tbody = document.getElementById("compare-table-body");
    tbody.replaceChildren();

    function addRow(metric, leftVal, rightVal) {
      const tr = el("tr", null);
      tr.appendChild(el("td", null, metric));
      tr.appendChild(el("td", null, leftVal));
      tr.appendChild(el("td", null, rightVal));
      tbody.appendChild(tr);
    }

    addRow(
      "Active modules",
      left.modules.length + " (" + left.modules.join(", ") + ")",
      right.modules.length + " (" + right.modules.join(", ") + ")"
    );
    addRow(
      "Compile units",
      left.compile.length > 0 ? left.compile.join(", ") : "None",
      right.compile.length > 0 ? right.compile.join(", ") : "None"
    );
    addRow(
      "Package groups",
      left.groups.length > 0 ? left.groups.join(", ") : "None",
      right.groups.length > 0 ? right.groups.join(", ") : "None"
    );
    addRow(
      "Direct Arch requests",
      String(left.requested.length),
      String(right.requested.length)
    );
    addRow(
      "Complete image support",
      left.completeSupported ? "Supported (runtime included)" : "Desktop only (runtime omitted)",
      right.completeSupported ? "Supported (runtime included)" : "Desktop only (runtime omitted)"
    );
    addRow("Template fingerprint", left.template, right.template);

    const leftReqSet = new Set(left.requested);
    const rightReqSet = new Set(right.requested);
    const onlyLeft = left.requested.filter((p) => !rightReqSet.has(p));
    const onlyRight = right.requested.filter((p) => !leftReqSet.has(p));

    addRow(
      "Direct packages only in left (" + onlyLeft.length + ")",
      onlyLeft.length > 0 ? onlyLeft.join(", ") : "None",
      "—"
    );
    addRow(
      "Direct packages only in right (" + onlyRight.length + ")",
      "—",
      onlyRight.length > 0 ? onlyRight.join(", ") : "None"
    );
  }

  function renderSnippets(currentState) {
    const idSelect = document.getElementById("new-profile-id");
    idSelect.replaceChildren();
    for (const pid of MODEL.suggested_new_ids) {
      const opt = el("option", { value: pid }, "[" + pid + "]");
      if (pid === state.newProfileId) {
        opt.selected = true;
      }
      idSelect.appendChild(opt);
    }

    const safeProfileId = MODEL.suggested_new_ids.includes(state.newProfileId)
      ? state.newProfileId
      : MODEL.suggested_new_ids[0];

    const omitToml = currentState.explicitOmit.map((k) => '"' + k + '"').join(", ");
    const groupsToml = currentState.groups.map((g) => '"' + g + '"').join(", ");

    const tomlLines = [
      "# Preview entry for config/profiles.toml (not written automatically)",
      "# Derived from checked-in profile: " + state.profileId,
      "# Groups are copied from " + state.profileId + " to match --omit behavior.",
      "[" + safeProfileId + "]",
      "omit = [" + omitToml + "]",
      "groups = [" + groupsToml + "]"
    ];
    document.getElementById("toml-snippet").textContent = tomlLines.join("\n");

    const omitArgs = currentState.extraOmit.map((k) => " --omit " + k).join("");
    const profileFlag = " --profile " + state.profileId;
    const cmds = [
      "python -IB packaging/catalog.py modules" + profileFlag + omitArgs,
      "python -IB packaging/catalog.py packages" + profileFlag + omitArgs,
      "python -IB packaging/catalog.py requested" + profileFlag + omitArgs,
      "python -IB packaging/catalog.py template" + profileFlag + omitArgs,
      "python -IB packaging/catalog.py json" + profileFlag + omitArgs
    ];
    if (currentState.completeSupported) {
      cmds.push("python -IB packaging/catalog.py json" + profileFlag + omitArgs + " --complete");
    }
    document.getElementById("cli-snippet").textContent = cmds.join("\n");
  }

  function renderAll() {
    const baseState = computeClosure(state.profileId, new Set());
    const currentState = computeClosure(state.profileId, state.extraOmit);
    renderProfileCards();
    renderSummary(baseState, currentState);
    renderComponents(baseState, currentState);
    renderDiff(baseState, currentState);
    renderPackageExplorer(baseState, currentState);
    renderComparison(currentState);
    renderSnippets(currentState);
  }

  // Wire static controls once.
  document.getElementById("theme-toggle").addEventListener("click", function () {
    state.theme = state.theme === "twilight" ? "light" : "twilight";
    applyTheme();
  });

  document.getElementById("reset-omissions").addEventListener("click", function () {
    state.extraOmit.clear();
    renderAll();
  });

  document.getElementById("pkg-search").addEventListener("input", function (evt) {
    state.pkgQuery = evt.target.value || "";
    const baseState = computeClosure(state.profileId, new Set());
    const currentState = computeClosure(state.profileId, state.extraOmit);
    renderPackageExplorer(baseState, currentState);
  });

  document.getElementById("pkg-source-filter").addEventListener("change", function (evt) {
    state.pkgSourceFilter = evt.target.value || "all";
    const baseState = computeClosure(state.profileId, new Set());
    const currentState = computeClosure(state.profileId, state.extraOmit);
    renderPackageExplorer(baseState, currentState);
  });

  document.getElementById("compare-left").addEventListener("change", function (evt) {
    state.compareLeft = evt.target.value;
    const currentState = computeClosure(state.profileId, state.extraOmit);
    renderComparison(currentState);
  });

  document.getElementById("compare-right").addEventListener("change", function (evt) {
    state.compareRight = evt.target.value;
    const currentState = computeClosure(state.profileId, state.extraOmit);
    renderComparison(currentState);
  });

  document.getElementById("new-profile-id").addEventListener("change", function (evt) {
    state.newProfileId = evt.target.value;
    const currentState = computeClosure(state.profileId, state.extraOmit);
    renderSnippets(currentState);
  });

  applyTheme();
  renderAll();
})();
"""
