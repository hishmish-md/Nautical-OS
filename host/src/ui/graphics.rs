use super::{Host, common::*};
use crate::graphics::{
    BaselineComparison, FULL_TARGET_MIB, GpuSample, GpuUnavailable, GraphicsSession,
    HistoryRelation, LIGHT_TARGET_MIB, ProbeError, ProbeOutcome, TargetAssessment, TargetDelta,
    format_gib, format_mib, format_mib_gib, format_signed_mib_gib,
};
use gtk::prelude::*;
use std::rc::Rc;

fn level_bar(fraction: f64, high: bool, tooltip: &str) -> gtk::LevelBar {
    let bar = gtk::LevelBar::new();
    bar.set_min_value(0.0);
    bar.set_max_value(1.0);
    bar.set_mode(gtk::LevelBarMode::Continuous);
    bar.remove_offset_value(Some("low"));
    bar.remove_offset_value(Some("high"));
    bar.remove_offset_value(Some("full"));
    bar.set_value(fraction.clamp(0.0, 1.0));
    bar.add_css_class("gpu-level");
    if high {
        bar.add_css_class("high");
    }
    bar.set_tooltip_text(Some(tooltip));
    bar
}

fn stat_box(value: &str, caption: &str) -> gtk::Box {
    let field = column(4);
    field.add_css_class("stripe");
    field.append(&label(value, "strong"));
    field.append(&label(caption, "muted"));
    field
}

fn target_card(name: &str, sample: GpuSample, assessment: TargetAssessment) -> gtk::Box {
    let panel = tile();
    let top = row(8);
    let title = label(name, "heading");
    title.set_hexpand(true);
    top.append(&title);
    let (badge_text, badge_style) = if assessment.over_budget {
        ("Over target", "alert")
    } else {
        ("Below target", "ok")
    };
    top.append(&pill(badge_text, badge_style));
    panel.append(&top);

    panel.append(&label(
        &format!("Session target · {}", format_mib_gib(assessment.target_mib)),
        "muted",
    ));

    let bar_tip = format!(
        "{} used against {} target",
        format_mib_gib(sample.used_mib),
        format_mib(assessment.target_mib)
    );
    panel.append(&level_bar(
        assessment.bar_fraction,
        assessment.over_budget,
        &bar_tip,
    ));

    let distance_text = match assessment.delta {
        TargetDelta::Below { remaining_mib } => {
            format!("{} below target", format_mib_gib(remaining_mib))
        }
        TargetDelta::Above { over_mib } => {
            format!("{} above target", format_mib_gib(over_mib))
        }
    };
    panel.append(&label(&distance_text, "strong"));
    panel.append(&label(
        &format!("Physical free · {}", format_mib_gib(sample.free_mib)),
        "muted",
    ));

    if let Some(shortfall) = assessment.physical_shortfall_mib {
        panel.append(&stripe(&format!(
            "Card capacity ({}) is {} below this target. Physical free space is the tighter bound.",
            format_mib_gib(sample.total_mib),
            format_mib_gib(shortfall),
        )));
    }
    panel
}

fn render_sample(host: &Rc<Host>, session: &GraphicsSession, sample: GpuSample) {
    let v = &host.content;

    let vram = tile();
    let head = row(8);
    let left = row(8);
    left.set_hexpand(true);
    left.append(&icon("video-display-symbolic", "glyph"));
    left.append(&label("NVIDIA GPU 0", "heading"));
    head.append(&left);
    if let Some(time) = session.latest_time.as_deref() {
        head.append(&pill(&format!("Sampled {time}"), "note"));
    }
    vram.append(&head);

    let pct = sample.used_percent();
    let hero = row(12);
    let main_num = label(&format!("{pct:.1}% used"), "metric");
    main_num.set_hexpand(true);
    hero.append(&main_num);
    if let Some(util) = sample.utilization_pct {
        hero.append(&pill(&format!("GPU load {util}%"), ""));
    } else {
        hero.append(&pill("GPU load unavailable", ""));
    }
    vram.append(&hero);

    vram.append(&level_bar(
        sample.used_fraction(),
        pct >= 90.0,
        &format!(
            "{} of {} used on GPU 0",
            format_mib_gib(sample.used_mib),
            format_mib_gib(sample.total_mib)
        ),
    ));

    let stats = row(10);
    stats.set_homogeneous(true);
    stats.append(&stat_box(&format_mib_gib(sample.used_mib), "Used total"));
    stats.append(&stat_box(
        &format_mib_gib(sample.free_mib),
        "Free before card limit",
    ));
    stats.append(&stat_box(
        &format_mib_gib(sample.total_mib),
        "GPU 0 capacity",
    ));
    vram.append(&stats);
    vram.append(&label(
        "One-time snapshot of Linux GPU 0. Nothing polls in the background.",
        "muted",
    ));
    v.append(&vram);

    let light = target_card(
        "Light target",
        sample,
        sample.assess_target(LIGHT_TARGET_MIB),
    );
    let full = target_card("Full target", sample, sample.assess_target(FULL_TARGET_MIB));
    v.append(&pair(&light, &full));

    v.append(&stripe(
        "8,192 MiB Light and 12,288 MiB Full are combined session targets including other apps, not reserved VRAM. Usage varies with open apps and does not guarantee model fit.",
    ));

    if let (Some(base), Some(comparison)) = (session.baseline.as_ref(), session.baseline_comparison())
    {
        let compare = tile();
        let top = row(8);
        top.append(&heading(
            "Baseline comparison",
            &format!(
                "Baseline from sample {} ({}) in memory only",
                base.sequence, base.captured_at
            ),
        ));
        let reset = button("Reset baseline", "");
        reset.set_tooltip_text(Some("Set the latest sample as the in-memory baseline."));
        host.connect(&reset, Host::reset_graphics_baseline);
        let clear_btn = button("Clear", "flat");
        clear_btn.set_tooltip_text(Some("Clear in-memory baseline and sample history."));
        host.connect(&clear_btn, Host::clear_graphics_samples);
        top.append(&reset);
        top.append(&clear_btn);
        compare.append(&top);

        match comparison {
            BaselineComparison::SameCapacity(diff) => {
                let metrics = row(10);
                metrics.set_homogeneous(true);
                metrics.append(&stat_box(
                    &format_mib_gib(diff.baseline_free_mib),
                    "Baseline free",
                ));
                metrics.append(&stat_box(
                    &format_mib_gib(diff.current_free_mib),
                    "Latest free",
                ));
                metrics.append(&stat_box(
                    &format_signed_mib_gib(diff.used_diff_mib),
                    "Used change",
                ));
                metrics.append(&stat_box(
                    &format_signed_mib_gib(diff.free_diff_mib),
                    "Free change",
                ));
                compare.append(&metrics);
            }
            BaselineComparison::CapacityChanged {
                baseline_total_mib,
                current_total_mib,
            } => {
                compare.append(&stripe(&format!(
                    "Reported GPU 0 capacity changed from {} to {}. Reset the baseline to compare on the current capacity.",
                    format_mib_gib(baseline_total_mib),
                    format_mib_gib(current_total_mib),
                )));
            }
        }
        v.append(&compare);
    }

    if !session.history.is_empty() {
        let hist = tile();
        hist.append(&heading(
            "Recent samples",
            "Up to 5 manual samples in memory for GPU 0.",
        ));
        let list = column(0);
        for entry in &session.history {
            let line = row(10);
            line.add_css_class("row");
            let info = column(2);
            info.set_hexpand(true);
            info.append(&label(
                &format!("Sample {} · {}", entry.sequence, entry.captured_at),
                "strong",
            ));
            info.append(&label(
                &format!(
                    "{} ({}) used · {} ({}) free",
                    format_gib(entry.sample.used_mib),
                    format_mib(entry.sample.used_mib),
                    format_gib(entry.sample.free_mib),
                    format_mib(entry.sample.free_mib),
                ),
                "mono",
            ));
            line.append(&info);
            let (delta_text, delta_style) = match entry.relation {
                HistoryRelation::Baseline => ("Baseline".to_owned(), "note"),
                HistoryRelation::Unchanged => ("0 MiB unchanged".to_owned(), ""),
                HistoryRelation::Delta(d) => (format_signed_mib_gib(d), ""),
                HistoryRelation::CapacityChanged => ("Different capacity".to_owned(), "alert"),
            };
            line.append(&pill(&delta_text, delta_style));
            list.append(&line);
        }
        hist.append(&list);
        v.append(&hist);
    }
}

fn render_no_nvidia_guide(v: &gtk::Box, virtual_graphics: bool) {
    let status = tile();
    let top = row(10);
    let left = row(10);
    left.set_hexpand(true);
    left.append(&icon("video-display-symbolic", "mark"));
    let (title, reason) = if virtual_graphics {
        (
            "Virtual display detected",
            "No NVIDIA card is attached to this virtual machine, so GPU memory counters are unavailable.",
        )
    } else {
        (
            "No NVIDIA GPU detected",
            "No NVIDIA display adapter was found, so GPU memory counters are unavailable.",
        )
    };
    left.append(&heading(title, reason));
    top.append(&left);
    top.append(&pill("No GPU readings", ""));
    status.append(&top);
    v.append(&status);

    let tiers = tile();
    tiers.append(&heading(
        "Local model options on CPU",
        "Check free system RAM in Overview and service state in Services.",
    ));
    let options = row(10);
    options.set_homogeneous(true);
    for (name, detail) in [
        ("CPU Light", "Smaller model in RAM via llama-server for lighter use."),
        ("CPU Full", "Larger model in RAM via llama-server needing more free memory."),
        ("No model", "Keep inference stopped. Desktop tools run normally without a model."),
    ] {
        let card = column(4);
        card.add_css_class("stripe");
        card.append(&label(name, "strong"));
        card.append(&label(detail, "muted"));
        options.append(&card);
    }
    tiers.append(&options);
    v.append(&tiers);

    let real_gpu = tile();
    real_gpu.append(&heading(
        "On an NVIDIA machine",
        "With the nvidia driver bound and /dev/nvidia0 present, open Graphics and press Sample GPU memory at idle, then again after loading a model. Watch total use against 8,192 MiB Light, 12,288 MiB Full and physical free space.",
    ));
    v.append(&real_gpu);
}

fn render_unavailable(v: &gtk::Box, reason: GpuUnavailable) {
    let card = tile();
    let top = row(10);
    let (title, detail) = match reason {
        GpuUnavailable::Sleeping => (
            "NVIDIA GPU is suspended",
            "The adapter reports a suspended or transitioning power state, so Host skipped the query.",
        ),
        GpuUnavailable::DriverUnbound => (
            "NVIDIA driver not bound",
            "An NVIDIA adapter was found, but the nvidia module is not loaded and bound.",
        ),
        GpuUnavailable::NodesMissing => (
            "NVIDIA device nodes missing",
            "Both /dev/nvidiactl and /dev/nvidia0 are needed before sampling GPU 0.",
        ),
        GpuUnavailable::ToolMissing => (
            "nvidia-smi not installed",
            "Install nvidia-utils for /usr/bin/nvidia-smi to sample GPU 0 memory.",
        ),
        GpuUnavailable::RootUser => (
            "Regular user account required",
            "Run Nautical Host as a regular desktop user to sample GPU 0.",
        ),
    };
    top.append(&heading(title, detail));
    top.append(&pill("Query skipped", "note"));
    card.append(&top);
    card.append(&stripe(
        "You can still check system RAM in Overview and choose CPU Light, CPU Full or No model.",
    ));
    v.append(&card);
}

fn render_error(v: &gtk::Box, err: ProbeError) {
    let card = tile();
    let detail = match err {
        ProbeError::Timeout => "The GPU 0 check timed out. Try sampling again.",
        ProbeError::Access => "Could not read GPU 0 memory counters under this account.",
        ProbeError::Malformed => "The GPU 0 check returned unexpected or incomplete values.",
        ProbeError::Truncated => "The GPU 0 check exceeded the output size limit.",
        ProbeError::Cancelled => "The GPU 0 check was cancelled.",
    };
    let top = row(10);
    top.append(&heading("GPU reading unavailable", detail));
    top.append(&pill("No reading", "alert"));
    card.append(&top);
    v.append(&card);
}

pub(super) fn render(host: &Rc<Host>) {
    let v = &host.content;
    let busy = host.graphics_busy.get();

    let sample_btn = action(
        "view-refresh-symbolic",
        if busy {
            "Sampling GPU 0…"
        } else {
            "Sample GPU memory"
        },
        "primary",
    );
    sample_btn.set_sensitive(!busy);
    sample_btn.set_tooltip_text(Some("Read NVIDIA GPU 0 memory once on demand."));
    host.connect(&sample_btn, Host::sample_graphics);

    v.append(&page_title(
        "Graphics",
        "Check total GPU 0 memory on demand before and after model use.",
        Some(&sample_btn),
    ));

    if busy {
        let waiting = tile();
        let line = row(10);
        let spin = gtk::Spinner::new();
        spin.start();
        line.append(&spin);
        line.append(&label("Checking GPU 0 memory…", "muted"));
        waiting.append(&line);
        v.append(&waiting);
    }

    let session = host.graphics.borrow();
    match session.latest {
        Some(ProbeOutcome::Sample(sample)) => render_sample(host, &session, sample),
        Some(ProbeOutcome::NoNvidia { virtual_graphics }) => {
            render_no_nvidia_guide(v, virtual_graphics)
        }
        Some(ProbeOutcome::Unavailable(reason)) => render_unavailable(v, reason),
        Some(ProbeOutcome::Error(err)) => render_error(v, err),
        None => {
            let intro = tile();
            let top = row(10);
            top.append(&icon("video-display-symbolic", "mark"));
            top.append(&heading(
                "On-demand GPU 0 check",
                "Use Sample GPU memory above to read NVIDIA GPU 0 VRAM once. Known suspended adapters are skipped, and systems without NVIDIA hardware show CPU and no-model guidance.",
            ));
            intro.append(&top);
            v.append(&intro);

            v.append(&stripe(
                "8,192 MiB Light and 12,288 MiB Full are combined session targets including other desktop apps, not reserved memory. Nothing runs in the background or writes samples to disk.",
            ));
        }
    }
}
