use std::collections::BTreeMap;
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::process::Command as ProcessCommand;

use serde_json::json;

use crate::catalog::{load_catalog, CatalogEntry};
use crate::check::{run_check, write_human_report, CheckLimits};
use crate::checksum::{
    compute_model_checksums, verify_checksum_map, verify_directory_manifest, verify_gguf_sidecar,
};
use crate::cli::{Command, ConfigAction, ImportOptions, PullOptions, StartOptions, StartTarget};
use crate::config::{
    now_epoch_secs, CustomModelEntry, ModelFormat, Preferences, ProviderPreference, RuntimeState,
    UserConfig,
};
use crate::error::{NauticalError, Result};
use crate::http_probe::{
    check_health, check_port_open, fetch_metrics, parse_activity_metrics, HealthStatus,
};
use crate::paths::{
    ensure_local_api_key, RuntimePaths, LOOPBACK_HOST, SERVED_MODEL_ALIAS, SYSTEMD_IDLE_TIMER_NAME,
    SYSTEMD_SERVICE_NAME,
};
use crate::provider::{
    build_launch_spec, detect_llama_gpu_backend, select_provider, LaunchOverrides, LaunchSpec,
    ModelPayloads, ProfileKind, RuntimeCapabilities, SelectedLaunch,
};
use crate::pull::pull_from_huggingface;
use crate::systemd::{
    is_systemd_user_available, query_unit_state, start_model_service, stop_idle_timer,
    stop_model_service, stop_pid_reliably, SystemdUnitState,
};
use crate::validate::{
    inspect_gguf_file, inspect_hf_directory, inspect_model_path, is_private_tmp_path,
    load_origin_metadata, validate_custom_name,
};

pub fn dispatch<W: Write>(cmd: Command, paths: &RuntimePaths, out: &mut W) -> Result<()> {
    match cmd {
        Command::Help => {
            let _ = write!(out, "{}", crate::cli::help_text());
            Ok(())
        }
        Command::Version => {
            let _ = writeln!(out, "nautical-model {}", env!("CARGO_PKG_VERSION"));
            Ok(())
        }
        Command::List => cmd_list(paths, out),
        Command::Catalog { json } => cmd_catalog(json, paths, out),
        Command::Status => cmd_status(paths, out),
        Command::Start(opts) => cmd_start(opts, paths, out),
        Command::Stop => cmd_stop(paths, out),
        Command::Import(opts) => cmd_import(opts, paths, out),
        Command::Pull(opts) => cmd_pull(opts, paths, out),
        Command::Forget(alias) => cmd_remove(&alias, false, paths, out),
        Command::Remove { alias, delete_file } => cmd_remove(&alias, delete_file, paths, out),
        Command::Check { json } => cmd_check(json, paths, out),
        Command::Config(action) => cmd_config(action, paths, out),
        Command::Serve => cmd_serve(paths),
        Command::IdleCheck => cmd_idle_check(paths, out),
    }
}

fn target_profile_kind(target: &StartTarget) -> ProfileKind {
    match target {
        StartTarget::Light => ProfileKind::Light,
        StartTarget::Full => ProfileKind::Full,
        StartTarget::Custom(_) => ProfileKind::Custom,
    }
}

fn cmd_list<W: Write>(paths: &RuntimePaths, out: &mut W) -> Result<()> {
    let cfg = UserConfig::load(paths)?;
    let state = RuntimeState::load(paths)?;
    let caps = RuntimeCapabilities::detect(paths);
    let unit_state = query_unit_state(SYSTEMD_SERVICE_NAME);
    let is_running = unit_state == SystemdUnitState::Active || check_port_open(paths.port);

    let active_label = if is_running {
        state.desired_target.as_deref()
    } else {
        None
    };

    let _ = writeln!(out, "MODELS");
    for profile in ["light", "full"] {
        let hf_path = paths.builtin_hf_dir(profile);
        let gguf_path = paths.builtin_gguf_path(profile);

        let mut origin_line: Option<String> = None;

        let hf_status = if hf_path.exists() {
            match inspect_hf_directory(&hf_path) {
                Ok(info) => {
                    origin_line = Some(info.origin_summary());
                    format!(
                        "present (hf, {}, {})",
                        info.quantization.as_deref().unwrap_or("unquantized"),
                        format_bytes(info.total_bytes)
                    )
                }
                Err(e) => format!("invalid ({e})"),
            }
        } else {
            "absent".into()
        };

        let gguf_status = if gguf_path.exists() {
            match inspect_gguf_file(&gguf_path) {
                Ok(info) => {
                    if origin_line.is_none() {
                        origin_line = Some(info.origin_summary());
                    }
                    format!("present ({})", format_bytes(info.total_bytes))
                }
                Err(e) => format!("invalid ({e})"),
            }
        } else {
            "absent".into()
        };

        let marker = if active_label == Some(profile) {
            " [active]"
        } else {
            ""
        };
        let _ = writeln!(out, "  {profile}{marker}");
        let _ = writeln!(out, "    hf:     {} -> {hf_status}", hf_path.display());
        let _ = writeln!(out, "    gguf:   {} -> {gguf_status}", gguf_path.display());
        if let Some(origin) = origin_line {
            let _ = writeln!(out, "    origin: {origin}");
        }
    }

    let _ = writeln!(out, "CUSTOM MODELS");
    if cfg.custom_models.is_empty() {
        let _ = writeln!(out, "  (none imported; use 'nautical-model import <PATH>')");
    } else {
        for (name, entry) in &cfg.custom_models {
            let is_default = cfg.active_custom.as_deref() == Some(name.as_str());
            let expected_label = format!("custom:{name}");
            let is_active = active_label == Some(expected_label.as_str())
                || (is_default && active_label == Some("custom"));
            let exists = entry.path.exists();
            let mut tags = Vec::new();
            if is_default {
                tags.push("default");
            }
            if is_active {
                tags.push("active");
            }
            if !exists {
                tags.push("missing");
            }
            let tag_str = if tags.is_empty() {
                String::new()
            } else {
                format!(" [{}]", tags.join(", "))
            };
            let _ = writeln!(
                out,
                "  {name}{tag_str} ({}, {}, checksums={})",
                entry.format.as_str(),
                format_bytes(entry.total_bytes),
                entry.checksums.len()
            );
            let _ = writeln!(out, "    path:   {}", entry.path.display());
            if let (Some(repo), Some(file)) = (&entry.source_repo, &entry.source_file) {
                let rev = entry.source_revision.as_deref().unwrap_or("main");
                let _ = writeln!(out, "    source: hf:{repo}/{file}@{rev}");
            }
            if let Some(meta) = load_origin_metadata(&entry.path) {
                let _ = writeln!(
                    out,
                    "    origin: {} (fine_tuned={})",
                    meta.origin_label(),
                    meta.fine_tuned
                        .map(|b| b.to_string())
                        .unwrap_or_else(|| "unknown".into())
                );
            }
        }
    }

    let _ = writeln!(out, "PROVIDERS");
    let gpu_line = match (caps.has_nvidia_gpu, caps.nvidia_vram) {
        (true, Some(vram)) => format!(
            "detected (cuda, total={} MiB, free={} MiB, spendable={} MiB)",
            vram.total_mib,
            vram.free_mib,
            vram.spendable_mib()
        ),
        (true, None) => "detected (cuda, vram=unknown)".into(),
        (false, _) => "none (cuda only)".into(),
    };
    let _ = writeln!(out, "  nvidia_gpu:   {gpu_line}");
    let _ = writeln!(
        out,
        "  vllm-gpu:     {} ({})",
        if caps.has_gpu_vllm {
            "available"
        } else {
            "missing"
        },
        paths.gpu_vllm_bin.display()
    );
    let _ = writeln!(
        out,
        "  vllm-cpu:     {} ({})",
        if caps.has_cpu_vllm {
            "available"
        } else {
            "missing"
        },
        paths.cpu_vllm_bin.display()
    );
    let _ = writeln!(
        out,
        "  llama-server: {} ({})",
        if caps.has_llama_server {
            "available"
        } else {
            "missing"
        },
        paths.llama_server_bin.display()
    );
    let _ = writeln!(
        out,
        "  llama_gpu:    {}",
        if detect_llama_gpu_backend(&caps) {
            "available (vulkan/cuda)"
        } else {
            "unavailable (cpu-only)"
        }
    );
    let _ = writeln!(out, "  no-ai:        supported (use 'nautical-model stop')");

    Ok(())
}

// A user can reuse an alias for a different GGUF. Match the registered
// digest of a pinned release or the exact source of an unpinned one. The
// launch path independently verifies content before starting a model.
fn installed_alias<'a>(entry: &CatalogEntry, cfg: &'a UserConfig) -> Option<&'a str> {
    cfg.custom_models.iter().find_map(|(alias, item)| {
        if item.format != ModelFormat::Gguf || !item.path.is_file() {
            return None;
        }
        let matches = match &entry.sha256 {
            Some(expected) => {
                let file = item.path.file_name()?.to_str()?;
                item.checksums.len() == 1 && item.checksums.get(file) == Some(expected)
            }
            None => {
                item.source_repo.as_deref() == Some(entry.repo.as_str())
                    && item.source_file.as_deref() == Some(entry.file.as_str())
                    && item.source_revision.as_deref().unwrap_or("main") == entry.revision
            }
        };
        matches.then_some(alias.as_str())
    })
}

fn cmd_catalog<W: Write>(json_out: bool, paths: &RuntimePaths, out: &mut W) -> Result<()> {
    let entries = load_catalog(paths)?;
    let cfg = UserConfig::load(paths)?;
    if json_out {
        // A matching import is usable as-is. Only offer catalog updates
        // for aliases that pass the puller's existing destination rules.
        let managed = std::fs::canonicalize(paths.user_model_dir()).ok();
        let rows: Vec<_> = entries
            .iter()
            .map(|entry| {
                let installed_alias = installed_alias(entry, &cfg);
                let can_update =
                    installed_alias
                        .zip(managed.as_ref())
                        .is_some_and(|(alias, dir)| {
                            !is_private_tmp_path(dir)
                                && validate_custom_name(alias).is_ok()
                                && crate::pull::check_destination(
                                    &cfg,
                                    &dir.join(format!("{alias}.gguf")),
                                    alias,
                                    &entry.repo,
                                    &entry.file,
                                )
                                .is_ok()
                        });
                json!({
                    "id": entry.id,
                    "name": entry.name,
                    "description": entry.description,
                    "repo": entry.repo,
                    "file": entry.file,
                    "revision": entry.revision,
                    "size_gib": entry.size_gib,
                    "recommended_vram_gib": entry.recommended_vram_gib,
                    "fine_tuned": entry.fine_tuned,
                    "base_model": entry.base_model,
                    "installed": installed_alias.is_some(),
                    "installed_alias": installed_alias,
                    "can_update": can_update,
                })
            })
            .collect();
        let serialized = serde_json::to_string_pretty(&json!({ "models": rows })).map_err(|e| {
            NauticalError::Service(format!("failed to serialize model catalog: {e}"))
        })?;
        let _ = writeln!(out, "{serialized}");
        return Ok(());
    }

    let _ = writeln!(out, "CATALOG");
    if entries.is_empty() {
        let _ = writeln!(out, "  (empty catalog; pass 'pull --repo <owner/repo>')");
        return Ok(());
    }
    for entry in entries {
        let size = entry
            .size_gib
            .map(|s| format!("{s:.1} GiB"))
            .unwrap_or_else(|| "size unknown".into());
        let installed = installed_alias(&entry, &cfg).is_some();
        let tag = if installed { " [installed]" } else { "" };
        let _ = writeln!(out, "  {}{tag}  ·  {} ({size})", entry.id, entry.name);
        let _ = writeln!(out, "    repo: {}  ({})", entry.repo, entry.file);
        if !entry.description.is_empty() {
            let _ = writeln!(out, "    note: {}", entry.description);
        }
    }
    Ok(())
}

fn cmd_status<W: Write>(paths: &RuntimePaths, out: &mut W) -> Result<()> {
    let cfg = UserConfig::load(paths)?;
    let state = RuntimeState::load(paths)?;
    let caps = RuntimeCapabilities::detect(paths);
    let unit_state = query_unit_state(SYSTEMD_SERVICE_NAME);
    let health = check_health(paths.port);

    let overall_state = match (&unit_state, &health) {
        (SystemdUnitState::Active, HealthStatus::Ready) => "running",
        (SystemdUnitState::Active, _) | (SystemdUnitState::Activating, _) => "starting",
        (SystemdUnitState::Failed, _) => "failed",
        (_, HealthStatus::Ready) => "running",
        _ => "stopped (no-ai)",
    };

    let is_live = overall_state == "running" || overall_state == "starting";

    let active_mode = if is_live {
        state.desired_target.as_deref().unwrap_or("unknown")
    } else {
        "no-ai"
    };

    let provider_str = if is_live {
        state
            .active_provider
            .or(state.desired_provider)
            .map(|p| p.as_str())
            .unwrap_or("unknown")
    } else {
        "none"
    };

    let health_str = match health {
        HealthStatus::Ready => "ready".to_string(),
        HealthStatus::Unreachable => "unreachable".to_string(),
        HealthStatus::Unhealthy(code) => format!("unhealthy (http {code})"),
    };

    let mut installed_profiles = Vec::new();
    for profile in ["light", "full"] {
        if paths.builtin_hf_dir(profile).exists() || paths.builtin_gguf_path(profile).exists() {
            installed_profiles.push(profile);
        }
    }
    let installed_str = if installed_profiles.is_empty() {
        "none".to_string()
    } else {
        installed_profiles.join(", ")
    };

    let _ = writeln!(out, "state: {overall_state}");
    let _ = writeln!(out, "mode: {active_mode}");
    let _ = writeln!(out, "installed_profiles: {installed_str}");
    let _ = writeln!(out, "provider: {provider_str}");
    let _ = writeln!(out, "endpoint: {}", paths.endpoint_url());
    let _ = writeln!(out, "bind: {}:{}", LOOPBACK_HOST, paths.port);
    let _ = writeln!(out, "model_alias: {SERVED_MODEL_ALIAS}");
    let _ = writeln!(out, "health: {health_str}");
    let _ = writeln!(
        out,
        "systemd_unit: {} ({})",
        SYSTEMD_SERVICE_NAME,
        unit_state.as_str()
    );
    let timer_state = query_unit_state(SYSTEMD_IDLE_TIMER_NAME);
    if timer_state != SystemdUnitState::Unavailable {
        let _ = writeln!(
            out,
            "idle_timer: {} ({})",
            SYSTEMD_IDLE_TIMER_NAME,
            timer_state.as_str()
        );
    }
    if overall_state == "failed" {
        let _ = writeln!(
            out,
            "diagnostic: service failed; inspect logs with 'journalctl --user -u {SYSTEMD_SERVICE_NAME} -n 50'"
        );
    }

    if let Some(p) = &state.desired_model_path {
        if is_live {
            let _ = writeln!(out, "model_path: {}", p.display());
            if let Some(meta) = load_origin_metadata(p) {
                let _ = writeln!(out, "model_origin: {}", meta.origin_label());
                if let Some(ft) = meta.fine_tuned {
                    let _ = writeln!(out, "fine_tuned: {ft}");
                }
                if let Some(base) = &meta.base_model {
                    let _ = writeln!(out, "base_model: {base}");
                }
            } else {
                let _ = writeln!(out, "model_origin: unknown (unmarked)");
            }
        }
    }

    if let Some(pid) = state.active_pid {
        if is_live {
            let _ = writeln!(out, "pid: {pid}");
        }
    }

    if let Some(reason) = &state.last_stop_reason {
        if overall_state.starts_with("stopped") {
            let _ = writeln!(out, "last_stop_reason: {reason}");
        }
    }

    if let Some(vram) = caps.nvidia_vram {
        let _ = writeln!(
            out,
            "nvidia_vram_mib: total={}, free={}, spendable={}",
            vram.total_mib,
            vram.free_mib,
            vram.spendable_mib()
        );
    }

    let _ = writeln!(
        out,
        "idle_unload_minutes: {}",
        if cfg.preferences.idle_unload_minutes == 0 {
            "disabled".to_string()
        } else {
            cfg.preferences.idle_unload_minutes.to_string()
        }
    );

    if is_live && cfg.preferences.idle_unload_minutes > 0 {
        let now = now_epoch_secs();
        let last = state
            .last_activity_epoch
            .or(state.started_at_epoch)
            .unwrap_or(now);
        let idle_secs = now.saturating_sub(last);
        let threshold_secs = u64::from(cfg.preferences.idle_unload_minutes) * 60;
        let remaining_secs = threshold_secs.saturating_sub(idle_secs);
        let _ = writeln!(out, "idle_seconds: {idle_secs}");
        let _ = writeln!(out, "idle_remaining_seconds: {remaining_secs}");
        if state.consecutive_metrics_failures > 0 {
            let _ = writeln!(
                out,
                "metrics_probe_warnings: {} consecutive failure(s); idle eviction paused",
                state.consecutive_metrics_failures
            );
        }
    }

    let _ = writeln!(
        out,
        "context_length: {}",
        state
            .desired_context_length
            .unwrap_or(cfg.preferences.context_length)
    );
    let _ = writeln!(
        out,
        "gpu_memory_utilization: {:.2}",
        state
            .desired_gpu_memory_utilization
            .unwrap_or(cfg.preferences.gpu_memory_utilization)
    );
    let _ = writeln!(
        out,
        "cpu_threads: {}",
        state
            .desired_cpu_threads
            .unwrap_or_else(|| cfg.preferences.effective_cpu_threads())
    );

    Ok(())
}

fn resolve_target_payloads(
    target: &StartTarget,
    cfg: &UserConfig,
    paths: &RuntimePaths,
) -> Result<(
    String,
    Option<String>,
    ModelPayloads,
    Option<CustomModelEntry>,
)> {
    match target {
        StartTarget::Light | StartTarget::Full => {
            let name = match target {
                StartTarget::Light => "light",
                StartTarget::Full => "full",
                _ => unreachable!(),
            };
            let hf_path = paths.builtin_hf_dir(name);
            let gguf_path = paths.builtin_gguf_path(name);

            let mut payloads = ModelPayloads::default();
            let mut last_err: Option<NauticalError> = None;

            if hf_path.exists() {
                match inspect_hf_directory(&hf_path) {
                    Ok(info) => payloads.hf = Some(info),
                    Err(e) => last_err = Some(e),
                }
            }
            if gguf_path.exists() {
                match inspect_gguf_file(&gguf_path) {
                    Ok(info) => payloads.gguf = Some(info),
                    Err(e) => {
                        if last_err.is_none() {
                            last_err = Some(e);
                        }
                    }
                }
            }

            if payloads.hf.is_none() && payloads.gguf.is_none() {
                if let Some(err) = last_err {
                    return Err(err);
                }
                return Err(NauticalError::NotFound(format!(
                    "model '{name}' is not installed (expected {} or {})",
                    hf_path.display(),
                    gguf_path.display()
                )));
            }

            Ok((name.to_string(), None, payloads, None))
        }
        StartTarget::Custom(explicit_name) => {
            let chosen_name = explicit_name
                .clone()
                .or_else(|| cfg.active_custom.clone())
                .ok_or_else(|| {
                    if cfg.custom_models.is_empty() {
                        NauticalError::NotFound(
                            "no custom model imported; run 'nautical-model import <PATH>' first"
                                .into(),
                        )
                    } else {
                        let names: Vec<&str> =
                            cfg.custom_models.keys().map(String::as_str).collect();
                        NauticalError::NotFound(format!(
                            "no default custom model selected (available: {}); run 'nautical-model start custom --name <alias>'",
                            names.join(", ")
                        ))
                    }
                })?;

            let entry = cfg.custom_models.get(&chosen_name).ok_or_else(|| {
                NauticalError::NotFound(format!(
                    "custom model '{chosen_name}' is not registered; run 'nautical-model list'"
                ))
            })?;

            let inspection = inspect_model_path(&entry.path)?;
            let mut payloads = ModelPayloads::default();
            match inspection.format {
                ModelFormat::HuggingFace => payloads.hf = Some(inspection),
                ModelFormat::Gguf => payloads.gguf = Some(inspection),
            }

            Ok((
                format!("custom:{chosen_name}"),
                Some(chosen_name),
                payloads,
                Some(entry.clone()),
            ))
        }
    }
}

fn verify_selected_checksums(
    selected: &SelectedLaunch,
    custom_entry: Option<&CustomModelEntry>,
    state: &RuntimeState,
) -> Result<(String, Option<String>)> {
    let path = &selected.inspection.canonical_path;
    let stamp = (selected.inspection.format == ModelFormat::Gguf)
        .then(|| {
            crate::checksum::verification_stamp(path, custom_entry.map(|entry| &entry.checksums))
        })
        .flatten();

    if let Some(entry) = custom_entry {
        if entry.checksums.is_empty() {
            return Ok(("skipped (no checksums recorded at import)".into(), None));
        }
        if stamp.is_some() && entry.verification_stamp == stamp {
            return Ok(("verified (cached file and digest unchanged)".into(), stamp));
        }
        if entry.format == ModelFormat::Gguf
            && (entry.checksums.len() != 1
                || !entry.checksums.contains_key(
                    path.file_name()
                        .and_then(|s| s.to_str())
                        .unwrap_or_default(),
                ))
        {
            return Err(NauticalError::ChecksumError(
                "GGUF checksum must identify the selected file".into(),
            ));
        }
        let base_dir = match entry.format {
            ModelFormat::HuggingFace => entry.path.as_path(),
            ModelFormat::Gguf => entry.path.parent().unwrap_or_else(|| Path::new(".")),
        };
        verify_checksum_map(base_dir, &entry.checksums)?;
        return Ok((format!("verified ({} files)", entry.checksums.len()), stamp));
    }

    if stamp.is_some()
        && state.verified_model_path.as_deref() == Some(path.as_path())
        && state.verified_model_stamp == stamp
    {
        return Ok((
            "verified (cached file and manifest unchanged)".into(),
            stamp,
        ));
    }

    match selected.inspection.format {
        ModelFormat::HuggingFace => {
            match verify_directory_manifest(&selected.inspection.canonical_path)? {
                Some(n) => Ok((format!("verified ({n} files from manifest)"), None)),
                None => Ok(("no manifest present".into(), None)),
            }
        }
        ModelFormat::Gguf => match verify_gguf_sidecar(&selected.inspection.canonical_path)? {
            Some(n) => Ok((format!("verified ({n} files from sidecar)"), stamp)),
            None => Ok(("no sidecar checksum present".into(), None)),
        },
    }
}

fn cmd_start<W: Write>(opts: StartOptions, paths: &RuntimePaths, out: &mut W) -> Result<()> {
    let mut cfg = UserConfig::load(paths)?;
    let mut state = RuntimeState::load(paths).unwrap_or_default();
    let caps = RuntimeCapabilities::detect(paths);

    let (target_label, custom_name, payloads, custom_entry) =
        resolve_target_payloads(&opts.target, &cfg, paths)?;

    let profile_kind = target_profile_kind(&opts.target);
    let preference = opts.provider.unwrap_or(cfg.preferences.prefer_provider);
    let user_gpu_limit = opts
        .gpu_memory_utilization
        .unwrap_or(cfg.preferences.gpu_memory_utilization);
    let explicit_gpu_memory = opts.gpu_memory_utilization.is_some();

    let selected = select_provider(
        &payloads,
        &caps,
        profile_kind,
        opts.cpu_only,
        preference,
        cfg.preferences.allow_gguf_fallback,
        user_gpu_limit,
        explicit_gpu_memory,
    )?;

    let verify = cfg.preferences.verify_checksums && !opts.no_verify;
    let (checksum_note, verified_stamp) = if verify {
        verify_selected_checksums(&selected, custom_entry.as_ref(), &state)?
    } else {
        ("skipped (--no-verify or disabled in config)".into(), None)
    };

    if is_private_tmp_path(&selected.inspection.canonical_path) {
        return Err(NauticalError::SecurityViolation(format!(
            "model path '{}' is under /tmp or /var/tmp, which nautical-model.service isolates with PrivateTmp=yes. Re-import it with 'nautical-model import' (GGUF files are copied into ~/.local/share/nautical/models/) or move it under your home directory.",
            selected.inspection.canonical_path.display()
        )));
    }

    let api_key_file = if selected.provider == crate::config::ProviderKind::LlamaServer {
        if opts.dry_run {
            Some(paths.api_key_path())
        } else {
            let key_path = paths.api_key_path();
            ensure_local_api_key(&key_path)?;
            Some(key_path)
        }
    } else {
        None
    };

    let overrides = LaunchOverrides {
        context_length: opts.context_length,
        gpu_memory_utilization: opts.gpu_memory_utilization,
        cpu_threads: opts.cpu_threads,
        api_key_file,
    };
    let spec = build_launch_spec(&selected, paths, &cfg.preferences, &overrides)?;

    if opts.dry_run {
        print_launch_plan(out, &target_label, &selected, &spec, paths, &checksum_note);
        return Ok(());
    }

    // Persist desired state and reset idle accounting / stale PID BEFORE starting/restarting systemd service.
    let switching = state.desired_target.as_deref().is_some()
        && state.desired_target.as_deref() != Some(target_label.as_str());
    state.desired_target = Some(target_label.clone());
    state.desired_custom_name = custom_name.clone();
    state.desired_cpu_only = opts.cpu_only;
    state.desired_provider = Some(selected.provider);
    state.requested_provider = Some(preference);
    state.requested_gpu_memory_utilization = opts.gpu_memory_utilization;
    state.desired_model_path = Some(selected.inspection.canonical_path.clone());
    state.desired_context_length = Some(spec.effective_context_length);
    state.desired_gpu_memory_utilization = spec
        .effective_gpu_memory_utilization
        .or(opts.gpu_memory_utilization);
    state.desired_cpu_threads = opts.cpu_threads;
    state.verify_checksums = verify;
    state.active_provider = None;
    state.active_pid = None;
    state.started_at_epoch = None;
    state.last_activity_epoch = None;
    state.last_request_counter = None;
    state.consecutive_metrics_failures = 0;
    if let Some(stamp) = verified_stamp {
        if let Some(alias) = custom_name.as_deref() {
            if let Some(entry) = cfg.custom_models.get_mut(alias) {
                if entry.verification_stamp.as_ref() != Some(&stamp) {
                    entry.verification_stamp = Some(stamp);
                    cfg.save(paths)?;
                }
            }
        } else {
            state.verified_model_path = Some(selected.inspection.canonical_path.clone());
            state.verified_model_stamp = Some(stamp);
        }
    }
    if switching {
        state.last_stop_reason = Some("switch".into());
    }
    state.save(paths)?;

    if !is_systemd_user_available() {
        return Err(NauticalError::Service(
            "systemd --user session is unavailable; state saved. Start manually with 'nautical-model serve' or run inside a systemd user session".into(),
        ));
    }

    let enable_idle = cfg.preferences.idle_unload_minutes > 0;
    start_model_service(enable_idle)?;
    std::thread::sleep(std::time::Duration::from_millis(350));
    let after_start = query_unit_state(SYSTEMD_SERVICE_NAME);
    if matches!(
        after_start,
        SystemdUnitState::Failed | SystemdUnitState::Inactive
    ) {
        return Err(NauticalError::Service(format!(
            "{SYSTEMD_SERVICE_NAME} exited immediately ({}). Inspect logs with 'journalctl --user -u {SYSTEMD_SERVICE_NAME} -n 50'",
            after_start.as_str()
        )));
    }

    let _ = writeln!(out, "action: started");
    let _ = writeln!(out, "target: {target_label}");
    let _ = writeln!(out, "provider: {}", spec.provider.as_str());
    let _ = writeln!(
        out,
        "model_path: {}",
        selected.inspection.canonical_path.display()
    );
    let _ = writeln!(out, "origin: {}", selected.inspection.origin_summary());
    let _ = writeln!(out, "endpoint: {}", paths.endpoint_url());
    let _ = writeln!(out, "model_alias: {SERVED_MODEL_ALIAS}");
    let _ = writeln!(out, "context_length: {}", spec.effective_context_length);
    if let Some(gpu_util) = spec.effective_gpu_memory_utilization {
        let _ = writeln!(out, "gpu_memory_utilization: {gpu_util:.2}");
    }
    let _ = writeln!(out, "checksums: {checksum_note}");
    let _ = writeln!(
        out,
        "guidance: Loading can take time. Run 'nautical-model status' and wait for the server to be ready before 'nautical-model check'."
    );
    for w in &spec.warnings {
        let _ = writeln!(out, "warning: {w}");
    }
    Ok(())
}

fn print_launch_plan<W: Write>(
    out: &mut W,
    target_label: &str,
    selected: &SelectedLaunch,
    spec: &LaunchSpec,
    paths: &RuntimePaths,
    checksum_note: &str,
) {
    let inspection = &selected.inspection;
    let _ = writeln!(out, "mode: dry-run");
    let _ = writeln!(out, "target: {target_label}");
    let _ = writeln!(out, "provider: {}", spec.provider.as_str());
    let _ = writeln!(out, "format: {}", inspection.format.as_str());
    let _ = writeln!(
        out,
        "quantization: {}",
        inspection.quantization.as_deref().unwrap_or("none")
    );
    let _ = writeln!(out, "origin: {}", inspection.origin_summary());
    let _ = writeln!(out, "model_path: {}", inspection.canonical_path.display());
    let _ = writeln!(out, "bind: {}:{}", LOOPBACK_HOST, paths.port);
    let _ = writeln!(out, "endpoint: {}", paths.endpoint_url());
    let _ = writeln!(out, "model_alias: {SERVED_MODEL_ALIAS}");
    let _ = writeln!(out, "checksums: {checksum_note}");
    let _ = writeln!(out, "executable: {}", spec.executable.display());
    let _ = writeln!(out, "args: {}", spec.args.join(" "));
    let _ = writeln!(out, "context_length: {}", spec.effective_context_length);
    if let Some(gpu_util) = spec.effective_gpu_memory_utilization {
        let _ = writeln!(out, "gpu_memory_utilization: {gpu_util:.2}");
    }
    if let Some(plan) = &selected.gpu_plan {
        if let Some(spendable) = plan.spendable_mib {
            let _ = writeln!(out, "gpu_spendable_mib: {spendable}");
        }
        if let Some(budget) = plan.target_budget_mib {
            let _ = writeln!(out, "gpu_target_budget_mib: {budget}");
        }
    }
    for w in &spec.warnings {
        let _ = writeln!(out, "warning: {w}");
    }
    let _ = writeln!(out, "offline_env:");
    for (k, v) in &spec.env {
        let _ = writeln!(out, "  {k}={v}");
    }
}

fn cmd_stop<W: Write>(paths: &RuntimePaths, out: &mut W) -> Result<()> {
    stop_internal(paths, "user")?;
    let _ = writeln!(out, "action: stopped");
    let _ = writeln!(out, "mode: no-ai");
    let _ = writeln!(out, "endpoint: {}", paths.endpoint_url());
    Ok(())
}

fn stop_internal(paths: &RuntimePaths, reason: &str) -> Result<()> {
    let mut state = RuntimeState::load(paths).unwrap_or_default();

    if is_systemd_user_available() {
        stop_model_service(paths.port)?;
    } else if let Some(pid) = state.active_pid {
        stop_pid_reliably(pid, paths.port)?;
    }

    state.active_provider = None;
    state.active_pid = None;
    state.started_at_epoch = None;
    state.last_activity_epoch = None;
    state.last_request_counter = None;
    state.consecutive_metrics_failures = 0;
    state.last_stop_reason = Some(reason.to_string());
    state.save(paths)?;
    Ok(())
}

fn cmd_remove<W: Write>(
    raw_alias: &str,
    delete_file: bool,
    paths: &RuntimePaths,
    out: &mut W,
) -> Result<()> {
    let alias = raw_alias.trim();
    if alias.is_empty() {
        return Err(NauticalError::InvalidArgs(
            "usage: nautical-model remove <alias> [--delete-file]".into(),
        ));
    }
    if matches!(alias, "light" | "full" | "custom" | "none") {
        return Err(NauticalError::InvalidArgs(format!(
            "cannot remove system profile '{alias}'; only user aliases can be removed"
        )));
    }
    let alias = validate_custom_name(alias)?;

    let mut cfg = UserConfig::load(paths)?;
    if !cfg.custom_models.contains_key(&alias) {
        return Err(NauticalError::NotFound(format!(
            "custom model '{alias}' is not registered; run 'nautical-model list'"
        )));
    }

    let mut state = RuntimeState::load(paths).unwrap_or_default();
    let unit_state = query_unit_state(SYSTEMD_SERVICE_NAME);
    let is_live = matches!(
        unit_state,
        SystemdUnitState::Active | SystemdUnitState::Activating
    ) || check_port_open(paths.port);

    let expected_target = format!("custom:{alias}");
    let target_matches = state.desired_target.as_deref() == Some(expected_target.as_str())
        || state.desired_custom_name.as_deref() == Some(alias.as_str())
        || (state.desired_target.as_deref() == Some("custom")
            && cfg.active_custom.as_deref() == Some(alias.as_str()));

    if is_live && target_matches {
        return Err(NauticalError::Service(format!(
            "cannot remove running custom model '{alias}'; stop it first with 'nautical-model stop'"
        )));
    }

    // Remove registry metadata atomically; only unlink files when --delete-file is set
    // and the canonical target lives inside ~/.local/share/nautical/models.
    let removed = cfg
        .custom_models
        .remove(&alias)
        .expect("verified key exists");
    let default_status = if cfg.active_custom.as_deref() == Some(alias.as_str()) {
        cfg.active_custom = None;
        "cleared"
    } else {
        "unchanged"
    };
    cfg.save(paths)?;

    // Clean up stale non-running state references so no dangling pointer remains.
    if !is_live && target_matches {
        state.desired_target = None;
        state.desired_custom_name = None;
        state.desired_model_path = None;
        state.desired_provider = None;
        state.requested_provider = None;
        state.requested_gpu_memory_utilization = None;
        state.save(paths)?;
    }

    let mut deleted_file: Option<PathBuf> = None;
    if delete_file {
        let managed_root = paths.user_model_dir();
        if let (Ok(root_canon), Ok(target_canon)) = (
            std::fs::canonicalize(&managed_root),
            std::fs::canonicalize(&removed.path),
        ) {
            // Imports and pulls store canonical paths. A second alias may
            // still need this file, or the original path may now be a link
            // to a different payload. In both cases forget only the alias.
            if removed.format == ModelFormat::Gguf
                && target_canon == removed.path
                && target_canon.starts_with(&root_canon)
                && target_canon.is_file()
                && !cfg.custom_models.values().any(|m| m.path == target_canon)
            {
                std::fs::remove_file(&target_canon).map_err(|e| {
                    NauticalError::io(
                        format!("failed to delete model file '{}'", target_canon.display()),
                        e,
                    )
                })?;
                let sidecar =
                    PathBuf::from(format!("{}.nautical-model.json", target_canon.display()));
                if sidecar.is_file() {
                    let _ = std::fs::remove_file(&sidecar);
                }
                deleted_file = Some(target_canon);
            }
        }
    }

    let _ = writeln!(
        out,
        "action: {}",
        if deleted_file.is_some() {
            "removed"
        } else {
            "forgotten"
        }
    );
    let _ = writeln!(out, "name: {alias}");
    if let Some(deleted) = deleted_file {
        let _ = writeln!(out, "deleted_file: {}", deleted.display());
    } else {
        let _ = writeln!(out, "files_untouched: {}", removed.path.display());
    }
    let _ = writeln!(out, "default_custom: {default_status}");
    let _ = writeln!(out, "config: {}", paths.user_config_path.display());
    Ok(())
}

fn cmd_pull<W: Write>(opts: PullOptions, paths: &RuntimePaths, out: &mut W) -> Result<()> {
    let stdin_token = if opts.token_stdin {
        let mut buf = String::new();
        io::stdin()
            .take(1024)
            .read_to_string(&mut buf)
            .map_err(|e| NauticalError::io("failed to read Hugging Face token from stdin", e))?;
        let trimmed = buf.trim().to_owned();
        (!trimmed.is_empty()).then_some(trimmed)
    } else {
        None
    };

    let pulled = pull_from_huggingface(&opts, paths, stdin_token.as_deref())?;
    let _ = writeln!(
        out,
        "action: {}",
        if pulled.updated { "updated" } else { "pulled" }
    );
    let _ = writeln!(out, "name: {}", pulled.alias);
    let _ = writeln!(out, "repo: {}", pulled.repo);
    let _ = writeln!(out, "file: {}", pulled.file);
    let _ = writeln!(out, "revision: {}", pulled.revision);
    let _ = writeln!(out, "path: {}", pulled.path.display());
    let _ = writeln!(out, "size: {}", format_bytes(pulled.total_bytes));
    let _ = writeln!(out, "checksums_recorded: {}", pulled.checksums.len());
    let _ = writeln!(out, "default_custom: {}", pulled.default_custom);
    let _ = writeln!(out, "config: {}", paths.user_config_path.display());
    Ok(())
}

fn cmd_import<W: Write>(opts: ImportOptions, paths: &RuntimePaths, out: &mut W) -> Result<()> {
    let inspection = inspect_model_path(&opts.path)?;

    let raw_name = match opts.name {
        Some(n) => n,
        None => inspection
            .canonical_path
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or("custom-model")
            .to_string(),
    };
    let name = validate_custom_name(&raw_name)?;

    let mut model_path = inspection.canonical_path.clone();
    let mut copied_from_tmp = false;
    if is_private_tmp_path(&model_path) {
        match inspection.format {
            ModelFormat::Gguf => {
                let user_dir = paths.user_model_dir();
                crate::pull::ensure_private_dir(&user_dir)?;
                let canonical = std::fs::canonicalize(&user_dir)
                    .map_err(|e| NauticalError::io("cannot resolve managed model directory", e))?;
                if is_private_tmp_path(&canonical) {
                    return Err(NauticalError::SecurityViolation(
                        "Move the managed model directory outside /tmp and /var/tmp (PrivateTmp=yes).".into(),
                    ));
                }
                let dest = canonical.join(format!("{name}.gguf"));
                let mut src = std::fs::File::open(&model_path)
                    .map_err(|e| NauticalError::io("could not open source GGUF", e))?;
                let mut create = std::fs::OpenOptions::new();
                #[cfg(unix)]
                {
                    use std::os::unix::fs::OpenOptionsExt;
                    create.mode(0o600);
                }
                let mut output = create.create_new(true).write(true).open(&dest)
                    .map_err(|e| NauticalError::io(
                        "cannot create managed GGUF. If this name already exists, choose a different --name", e))?;
                match std::io::copy(&mut src, &mut output) {
                    Ok(bytes) if bytes == inspection.total_bytes => (),
                    outcome => {
                        let _ = std::fs::remove_file(&dest);
                        return Err(NauticalError::io(
                            "failed to finish copying GGUF from temporary storage",
                            outcome
                                .err()
                                .unwrap_or_else(|| std::io::Error::other("source size changed")),
                        ));
                    }
                }
                model_path = dest;
                copied_from_tmp = true;
            }
            ModelFormat::HuggingFace => {
                return Err(NauticalError::SecurityViolation(format!(
                    "model directory '{}' is under /tmp or /var/tmp, which nautical-model.service isolates with PrivateTmp=yes. Move it under your home directory before importing.",
                    model_path.display()
                )));
            }
        }
    }

    let (checksums, total_bytes) = if opts.no_checksum {
        (BTreeMap::new(), inspection.total_bytes)
    } else {
        compute_model_checksums(&model_path)?
    };

    let entry = CustomModelEntry {
        name: name.clone(),
        path: model_path.clone(),
        format: inspection.format,
        architecture: inspection.architecture.clone(),
        quantization: inspection.quantization.clone(),
        gpu_only: inspection.gpu_only,
        max_position_embeddings: inspection.max_position_embeddings,
        imported_at_epoch: now_epoch_secs(),
        total_bytes,
        verification_stamp: crate::checksum::verification_stamp(&model_path, Some(&checksums)),
        checksums: checksums.clone(),
        source_repo: None,
        source_file: None,
        source_revision: None,
    };

    let mut cfg = UserConfig::load(paths)?;
    let set_as_default = opts.set_default || cfg.active_custom.is_none();
    cfg.custom_models.insert(name.clone(), entry);
    if set_as_default {
        cfg.active_custom = Some(name.clone());
    }
    cfg.save(paths)?;

    let _ = writeln!(out, "action: imported");
    let _ = writeln!(out, "name: {name}");
    let _ = writeln!(out, "default_custom: {set_as_default}");
    let _ = writeln!(out, "format: {}", inspection.format.as_str());
    let _ = writeln!(out, "origin: {}", inspection.origin_summary());
    let _ = writeln!(out, "path: {}", model_path.display());
    if copied_from_tmp {
        let _ = writeln!(
            out,
            "note: copied out of PrivateTmp-isolated temporary directory into managed storage"
        );
    }
    if let Some(arch) = &inspection.architecture {
        let _ = writeln!(out, "architecture: {arch}");
    }
    if let Some(q) = &inspection.quantization {
        let _ = writeln!(out, "quantization: {q}");
    }
    let _ = writeln!(out, "gpu_only: {}", inspection.gpu_only);
    let _ = writeln!(out, "size: {}", format_bytes(total_bytes));
    let _ = writeln!(out, "checksums_recorded: {}", checksums.len());
    let _ = writeln!(out, "config: {}", paths.user_config_path.display());
    Ok(())
}

fn cmd_check<W: Write>(json: bool, paths: &RuntimePaths, out: &mut W) -> Result<()> {
    let report = run_check(paths, CheckLimits::default());
    if json {
        let serialized = serde_json::to_string_pretty(&report).map_err(|e| {
            NauticalError::Service(format!("failed to serialize check report: {e}"))
        })?;
        let _ = writeln!(out, "{serialized}");
    } else {
        write_human_report(out, &report, paths.port);
    }
    Ok(())
}

fn cmd_config<W: Write>(action: ConfigAction, paths: &RuntimePaths, out: &mut W) -> Result<()> {
    let mut cfg = UserConfig::load(paths)?;
    match action {
        ConfigAction::Show => {
            print_preferences(out, &cfg.preferences, paths);
            Ok(())
        }
        ConfigAction::Set { key, value } => {
            cfg.preferences.set_key(&key, &value)?;
            cfg.save(paths)?;
            let _ = writeln!(out, "updated: {key}={value}");
            let _ = writeln!(out, "config: {}", paths.user_config_path.display());
            Ok(())
        }
        ConfigAction::Reset => {
            cfg.preferences = Preferences::default();
            cfg.save(paths)?;
            let _ = writeln!(out, "action: reset preferences to defaults");
            print_preferences(out, &cfg.preferences, paths);
            Ok(())
        }
    }
}

fn print_preferences<W: Write>(out: &mut W, prefs: &Preferences, paths: &RuntimePaths) {
    let _ = writeln!(out, "config_path: {}", paths.user_config_path.display());
    let _ = writeln!(
        out,
        "gpu_memory_utilization: {:.2}",
        prefs.gpu_memory_utilization
    );
    let _ = writeln!(out, "context_length: {}", prefs.context_length);
    let _ = writeln!(
        out,
        "cpu_threads: {}",
        prefs
            .cpu_threads
            .map(|t| t.to_string())
            .unwrap_or_else(|| format!("auto ({})", prefs.effective_cpu_threads()))
    );
    let _ = writeln!(
        out,
        "llama_gpu_layers: {}",
        prefs
            .llama_gpu_layers
            .map(|n| n.to_string())
            .unwrap_or_else(|| "auto".into())
    );
    let _ = writeln!(
        out,
        "cpu_kv_cache_space_gib: {}",
        prefs.cpu_kv_cache_space_gib
    );
    let _ = writeln!(out, "max_num_seqs_gpu: {}", prefs.max_num_seqs_gpu);
    let _ = writeln!(out, "max_num_seqs_cpu: {}", prefs.max_num_seqs_cpu);
    let _ = writeln!(out, "idle_unload_minutes: {}", prefs.idle_unload_minutes);
    let _ = writeln!(out, "verify_checksums: {}", prefs.verify_checksums);
    let _ = writeln!(out, "allow_gguf_fallback: {}", prefs.allow_gguf_fallback);
    let _ = writeln!(out, "prefer_provider: {}", prefs.prefer_provider.as_str());
}

fn cmd_serve(paths: &RuntimePaths) -> Result<()> {
    let cfg = UserConfig::load(paths)?;
    let mut state = RuntimeState::load(paths)?;
    let caps = RuntimeCapabilities::detect(paths);

    let target_str = state.desired_target.clone().ok_or_else(|| {
        NauticalError::NotFound(
            "no target configured to serve; run 'nautical-model start <light|full|custom>'".into(),
        )
    })?;

    let target = if target_str == "light" {
        StartTarget::Light
    } else if target_str == "full" {
        StartTarget::Full
    } else if let Some(name) = target_str.strip_prefix("custom:") {
        StartTarget::Custom(Some(name.to_string()))
    } else if target_str == "custom" {
        StartTarget::Custom(state.desired_custom_name.clone())
    } else {
        return Err(NauticalError::Config(format!(
            "invalid desired_target '{target_str}' in state file"
        )));
    };

    let (_label, _cname, payloads, custom_entry) = resolve_target_payloads(&target, &cfg, paths)?;
    let profile_kind = target_profile_kind(&target);

    // A running model may have been using VRAM during the preview. Re-check
    // after systemd has stopped that model, preserving explicit user choices.
    let preference = state.requested_provider.unwrap_or_else(|| {
        state
            .desired_provider
            .map(|p| match p {
                crate::config::ProviderKind::VllmGpu => ProviderPreference::VllmGpu,
                crate::config::ProviderKind::VllmCpu => ProviderPreference::VllmCpu,
                crate::config::ProviderKind::LlamaServer => ProviderPreference::LlamaServer,
            })
            .unwrap_or(cfg.preferences.prefer_provider)
    });

    let user_gpu_limit = state
        .requested_gpu_memory_utilization
        .unwrap_or(cfg.preferences.gpu_memory_utilization);
    let explicit_gpu_memory = state.requested_gpu_memory_utilization.is_some();

    let selected = select_provider(
        &payloads,
        &caps,
        profile_kind,
        state.desired_cpu_only,
        preference,
        cfg.preferences.allow_gguf_fallback,
        user_gpu_limit,
        explicit_gpu_memory,
    )?;

    if state.verify_checksums && cfg.preferences.verify_checksums {
        let _ = verify_selected_checksums(&selected, custom_entry.as_ref(), &state)?;
    }

    let api_key_file = if selected.provider == crate::config::ProviderKind::LlamaServer {
        let key_path = paths.api_key_path();
        ensure_local_api_key(&key_path)?;
        Some(key_path)
    } else {
        None
    };

    let overrides = LaunchOverrides {
        context_length: state.desired_context_length,
        gpu_memory_utilization: state.requested_gpu_memory_utilization,
        cpu_threads: state.desired_cpu_threads,
        api_key_file,
    };
    let spec = build_launch_spec(&selected, paths, &cfg.preferences, &overrides)?;

    for w in &spec.warnings {
        eprintln!("warning: {w}");
    }

    let now = now_epoch_secs();
    state.active_provider = Some(spec.provider);
    state.desired_provider = Some(spec.provider);
    state.desired_model_path = Some(selected.inspection.canonical_path.clone());
    state.active_pid = Some(std::process::id());
    state.started_at_epoch = Some(now);
    state.last_activity_epoch = Some(now);
    state.last_request_counter = None;
    state.consecutive_metrics_failures = 0;
    state.desired_gpu_memory_utilization = spec.effective_gpu_memory_utilization;
    state.save(paths)?;

    let mut command = ProcessCommand::new(&spec.executable);
    command.args(&spec.args);
    for key in &spec.env_remove {
        command.env_remove(key);
    }
    for (k, v) in &spec.env {
        command.env(k, v);
    }

    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        let err = command.exec();
        Err(NauticalError::io(
            format!("failed to exec provider '{}'", spec.executable.display()),
            err,
        ))
    }

    #[cfg(not(unix))]
    {
        let status = command.status().map_err(|e| {
            NauticalError::io(
                format!("failed to spawn provider '{}'", spec.executable.display()),
                e,
            )
        })?;
        if status.success() {
            Ok(())
        } else {
            Err(NauticalError::Service(format!(
                "provider exited with status {status}"
            )))
        }
    }
}

fn cmd_idle_check<W: Write>(paths: &RuntimePaths, out: &mut W) -> Result<()> {
    let cfg = UserConfig::load(paths)?;
    let timeout_mins = cfg.preferences.idle_unload_minutes;
    if timeout_mins == 0 {
        stop_idle_timer();
        let _ = writeln!(out, "idle_check: disabled");
        return Ok(());
    }

    let unit_state = query_unit_state(SYSTEMD_SERVICE_NAME);
    if unit_state == SystemdUnitState::Activating {
        let mut state = RuntimeState::load(paths).unwrap_or_default();
        state.last_activity_epoch = Some(now_epoch_secs());
        state.consecutive_metrics_failures = 0;
        let _ = state.save(paths);
        let _ = writeln!(out, "idle_check: starting (skipping idle eviction)");
        return Ok(());
    }

    let port_open = check_port_open(paths.port);
    if unit_state != SystemdUnitState::Active && !port_open {
        // Stop idle timer so it does not spin while the service is stopped or failed.
        stop_idle_timer();
        let _ = writeln!(out, "idle_check: inactive");
        return Ok(());
    }

    let mut state = RuntimeState::load(paths)?;
    let now = now_epoch_secs();
    let timeout_secs = u64::from(timeout_mins) * 60;

    let Some(metrics_body) = fetch_metrics(paths.port) else {
        state.consecutive_metrics_failures = state.consecutive_metrics_failures.saturating_add(1);
        state.save(paths)?;
        let _ = writeln!(
            out,
            "idle_check: metrics_unavailable (failures={}; skipping eviction)",
            state.consecutive_metrics_failures
        );
        return Ok(());
    };

    let metrics = parse_activity_metrics(&metrics_body);
    if metrics.recognized_metrics == 0 {
        state.consecutive_metrics_failures = state.consecutive_metrics_failures.saturating_add(1);
        state.save(paths)?;
        let _ = writeln!(
            out,
            "idle_check: metrics_unrecognized (failures={}; skipping eviction)",
            state.consecutive_metrics_failures
        );
        return Ok(());
    }

    state.consecutive_metrics_failures = 0;

    // Never evict when any request is running, waiting, swapped, processing, or deferred.
    if metrics.active_requests > 0 {
        state.last_request_counter = Some(metrics.total_requests_or_tokens);
        state.last_activity_epoch = Some(now);
        state.save(paths)?;
        let _ = writeln!(
            out,
            "idle_check: active (in_flight={}, counter={})",
            metrics.active_requests, metrics.total_requests_or_tokens
        );
        return Ok(());
    }

    match state.last_request_counter {
        Some(prev) if metrics.total_requests_or_tokens > prev => {
            // Requests or tokens progressed since the last check.
            state.last_request_counter = Some(metrics.total_requests_or_tokens);
            state.last_activity_epoch = Some(now);
            state.save(paths)?;
            let _ = writeln!(
                out,
                "idle_check: active (in_flight=0, counter={})",
                metrics.total_requests_or_tokens
            );
            return Ok(());
        }
        Some(prev) if metrics.total_requests_or_tokens < prev => {
            // Counter reset indicates a fresh server restart; reset baseline without evicting.
            state.last_request_counter = Some(metrics.total_requests_or_tokens);
            state.last_activity_epoch = Some(now);
            state.save(paths)?;
            let _ = writeln!(
                out,
                "idle_check: reset (counter restarted at {})",
                metrics.total_requests_or_tokens
            );
            return Ok(());
        }
        None => {
            state.last_request_counter = Some(metrics.total_requests_or_tokens);
            // A turn can start and finish before the first timer tick. A
            // nonzero first sample is activity since launch, even when the
            // provider is now idle. Zero keeps the unused launch deadline.
            if state.last_activity_epoch.is_none() || metrics.total_requests_or_tokens > 0 {
                state.last_activity_epoch = Some(now);
                state.save(paths)?;
                let _ = writeln!(
                    out,
                    "idle_check: initialized (counter={})",
                    metrics.total_requests_or_tokens
                );
                return Ok(());
            }
        }
        Some(_) => {}
    }

    let last = state
        .last_activity_epoch
        .or(state.started_at_epoch)
        .unwrap_or(now);
    let idle_secs = now.saturating_sub(last);
    if idle_secs >= timeout_secs {
        stop_internal(paths, "idle_unload")?;
        let _ = writeln!(
            out,
            "idle_check: unloaded (idle_seconds={idle_secs}, threshold_seconds={timeout_secs})"
        );
    } else {
        state.save(paths)?;
        let _ = writeln!(
            out,
            "idle_check: idle (idle_seconds={idle_secs}, remaining_seconds={})",
            timeout_secs - idle_secs
        );
    }

    Ok(())
}

pub fn format_bytes(bytes: u64) -> String {
    const KIB: f64 = 1024.0;
    const MIB: f64 = KIB * 1024.0;
    const GIB: f64 = MIB * 1024.0;
    let b = bytes as f64;
    if b >= GIB {
        format!("{:.2} GiB", b / GIB)
    } else if b >= MIB {
        format!("{:.2} MiB", b / MIB)
    } else if b >= KIB {
        format!("{:.1} KiB", b / KIB)
    } else {
        format!("{bytes} B")
    }
}
