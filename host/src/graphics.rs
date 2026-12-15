//! Explicit, read-only NVIDIA GPU 0 memory sampling and session target math.
//! Never probes in the background, wakes a sleeping GPU or returns fake values.
use crate::commands::{self, Missing, NVIDIA_OUTPUT_LIMIT, NVIDIA_SMI_PATH};
use std::{
    fs,
    io::Read,
    os::unix::fs::FileTypeExt,
    path::Path,
    sync::atomic::{AtomicBool, Ordering},
};

/// Combined desktop + model session memory targets from Nautical runtime conventions.
pub const LIGHT_TARGET_MIB: u64 = 8 * 1024;
pub const FULL_TARGET_MIB: u64 = 12 * 1024;
pub const MAX_HISTORY: usize = 5;

const MAX_PCI_ENTRIES: usize = 512;
const MAX_SYSFS_BYTES: u64 = 64;
/// Upper sanity bound (16 TiB in MiB) so byte conversions never overflow u64.
const MAX_VRAM_MIB: u64 = 16 * 1024 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct GpuSample {
    pub total_mib: u64,
    pub used_mib: u64,
    pub free_mib: u64,
    pub utilization_pct: Option<u8>,
}

impl GpuSample {
    pub fn used_fraction(self) -> f64 {
        if self.total_mib == 0 {
            return 0.0;
        }
        (self.used_mib as f64 / self.total_mib as f64).clamp(0.0, 1.0)
    }

    pub fn used_percent(self) -> f64 {
        if self.total_mib == 0 {
            return 0.0;
        }
        (self.used_mib as f64 * 100.0 / self.total_mib as f64).clamp(0.0, 100.0)
    }

    pub fn assess_target(self, target_mib: u64) -> TargetAssessment {
        let delta = if self.used_mib <= target_mib {
            TargetDelta::Below {
                remaining_mib: target_mib - self.used_mib,
            }
        } else {
            TargetDelta::Above {
                over_mib: self.used_mib - target_mib,
            }
        };
        let bar_fraction = if target_mib == 0 {
            1.0
        } else {
            (self.used_mib as f64 / target_mib as f64).clamp(0.0, 1.0)
        };
        let physical_shortfall_mib = (self.total_mib < target_mib).then(|| target_mib - self.total_mib);
        TargetAssessment {
            target_mib,
            delta,
            bar_fraction,
            over_budget: self.used_mib > target_mib,
            physical_shortfall_mib,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TargetDelta {
    Below { remaining_mib: u64 },
    Above { over_mib: u64 },
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TargetAssessment {
    pub target_mib: u64,
    pub delta: TargetDelta,
    pub bar_fraction: f64,
    pub over_budget: bool,
    pub physical_shortfall_mib: Option<u64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BaselineDiff {
    pub baseline_free_mib: u64,
    pub current_free_mib: u64,
    pub used_diff_mib: i128,
    pub free_diff_mib: i128,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BaselineComparison {
    SameCapacity(BaselineDiff),
    CapacityChanged {
        baseline_total_mib: u64,
        current_total_mib: u64,
    },
}

impl BaselineComparison {
    pub fn between(baseline: GpuSample, current: GpuSample) -> Self {
        if current.total_mib != baseline.total_mib {
            return Self::CapacityChanged {
                baseline_total_mib: baseline.total_mib,
                current_total_mib: current.total_mib,
            };
        }
        Self::SameCapacity(BaselineDiff {
            baseline_free_mib: baseline.free_mib,
            current_free_mib: current.free_mib,
            used_diff_mib: current.used_mib as i128 - baseline.used_mib as i128,
            free_diff_mib: current.free_mib as i128 - baseline.free_mib as i128,
        })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HistoryRelation {
    Baseline,
    Unchanged,
    Delta(i128),
    CapacityChanged,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HistoryEntry {
    pub sequence: u32,
    pub captured_at: String,
    pub sample: GpuSample,
    pub relation: HistoryRelation,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GpuUnavailable {
    Sleeping,
    DriverUnbound,
    NodesMissing,
    ToolMissing,
    RootUser,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Preflight {
    Ready,
    NoNvidia { virtual_graphics: bool },
    Unavailable(GpuUnavailable),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProbeError {
    Timeout,
    Access,
    Malformed,
    Truncated,
    Cancelled,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProbeOutcome {
    Sample(GpuSample),
    NoNvidia { virtual_graphics: bool },
    Unavailable(GpuUnavailable),
    Error(ProbeError),
}

#[derive(Debug, Default, Clone)]
pub struct GraphicsSession {
    pub baseline: Option<HistoryEntry>,
    pub latest: Option<ProbeOutcome>,
    pub latest_time: Option<String>,
    pub history: Vec<HistoryEntry>,
    next_sequence: u32,
}

fn relation_to_baseline(base: &HistoryEntry, sequence: u32, sample: GpuSample) -> HistoryRelation {
    if sequence == base.sequence {
        return HistoryRelation::Baseline;
    }
    if sample.total_mib != base.sample.total_mib {
        return HistoryRelation::CapacityChanged;
    }
    let diff = sample.used_mib as i128 - base.sample.used_mib as i128;
    if diff == 0 {
        HistoryRelation::Unchanged
    } else {
        HistoryRelation::Delta(diff)
    }
}

impl GraphicsSession {
    pub fn record_outcome(&mut self, outcome: ProbeOutcome, captured_at: String) {
        if let ProbeOutcome::Sample(sample) = outcome {
            self.next_sequence = self.next_sequence.saturating_add(1);
            let sequence = self.next_sequence;
            let entry = if let Some(base) = self.baseline.as_ref() {
                HistoryEntry {
                    sequence,
                    captured_at: captured_at.clone(),
                    sample,
                    relation: relation_to_baseline(base, sequence, sample),
                }
            } else {
                let first = HistoryEntry {
                    sequence,
                    captured_at: captured_at.clone(),
                    sample,
                    relation: HistoryRelation::Baseline,
                };
                self.baseline = Some(first.clone());
                first
            };
            self.history.insert(0, entry);
            self.history.truncate(MAX_HISTORY);
        }
        self.latest = Some(outcome);
        self.latest_time = Some(captured_at);
    }

    pub fn baseline_comparison(&self) -> Option<BaselineComparison> {
        let base = self.baseline.as_ref()?;
        let ProbeOutcome::Sample(current) = self.latest? else {
            return None;
        };
        Some(BaselineComparison::between(base.sample, current))
    }

    pub fn reset_baseline(&mut self) {
        match (self.latest, self.latest_time.as_ref()) {
            (Some(ProbeOutcome::Sample(sample)), Some(captured_at)) => {
                let new_base = HistoryEntry {
                    sequence: self.next_sequence,
                    captured_at: captured_at.clone(),
                    sample,
                    relation: HistoryRelation::Baseline,
                };
                for entry in &mut self.history {
                    entry.relation = relation_to_baseline(&new_base, entry.sequence, entry.sample);
                }
                self.baseline = Some(new_base);
            }
            _ => {
                self.baseline = None;
            }
        }
    }

    pub fn clear_samples(&mut self) {
        self.baseline = None;
        self.latest = None;
        self.latest_time = None;
        self.history.clear();
        self.next_sequence = 0;
    }
}

#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
struct PciSummary {
    has_nvidia: bool,
    nvidia_bound: bool,
    nvidia_sleeping: bool,
    has_virtual: bool,
}

fn is_pci_address(name: &str) -> bool {
    let b = name.as_bytes();
    if b.len() != 12 {
        return false;
    }
    let hex = |idx: usize| b[idx].is_ascii_hexdigit();
    hex(0)
        && hex(1)
        && hex(2)
        && hex(3)
        && b[4] == b':'
        && hex(5)
        && hex(6)
        && b[7] == b':'
        && hex(8)
        && hex(9)
        && b[10] == b'.'
        && matches!(b[11], b'0'..=b'7')
}

fn is_display_class(raw: &str) -> bool {
    let b = raw.as_bytes();
    b.len() == 8
        && b[0] == b'0'
        && matches!(b[1], b'x' | b'X')
        && b[2] == b'0'
        && b[3] == b'3'
        && b[4..].iter().all(u8::is_ascii_hexdigit)
}

fn read_sysfs_trimmed(path: &Path) -> Option<String> {
    let meta = fs::symlink_metadata(path).ok()?;
    if !meta.is_file() {
        return None;
    }
    let file = fs::File::open(path).ok()?;
    let mut bytes = Vec::new();
    file.take(MAX_SYSFS_BYTES + 1)
        .read_to_end(&mut bytes)
        .ok()?;
    if bytes.len() as u64 > MAX_SYSFS_BYTES {
        return None;
    }
    let text = String::from_utf8(bytes).ok()?;
    Some(text.trim().to_ascii_lowercase())
}

fn driver_name(device_dir: &Path) -> Option<String> {
    fs::read_link(device_dir.join("driver"))
        .ok()?
        .file_name()?
        .to_str()
        .map(str::to_owned)
}

fn is_virtual_vendor(vendor: &str) -> bool {
    matches!(
        vendor,
        "0x1af4" | "0x1234" | "0x1b36" | "0x15ad" | "0x80ee" | "0x1414"
    )
}

fn is_virtual_driver(driver: &str) -> bool {
    matches!(
        driver,
        "virtio-pci"
            | "bochs-drm"
            | "qxl"
            | "vmwgfx"
            | "vboxvideo"
            | "hyperv_drm"
            | "simple-framebuffer"
    )
}

fn is_sleeping_status(status: &str) -> bool {
    matches!(status, "suspended" | "suspending" | "resuming")
}

fn inspect_pci_dir(pci_dir: &Path) -> PciSummary {
    let mut summary = PciSummary::default();
    let Ok(entries) = fs::read_dir(pci_dir) else {
        return summary;
    };
    for (index, entry) in entries.enumerate() {
        if index >= MAX_PCI_ENTRIES {
            break;
        }
        let Ok(entry) = entry else {
            continue;
        };
        let name = entry.file_name();
        let Some(name_str) = name.to_str() else {
            continue;
        };
        if !is_pci_address(name_str) {
            continue;
        }
        let path = entry.path();
        let Some(class) = read_sysfs_trimmed(&path.join("class")) else {
            continue;
        };
        if !is_display_class(&class) {
            continue;
        }
        let vendor = read_sysfs_trimmed(&path.join("vendor")).unwrap_or_default();
        let driver = driver_name(&path);
        if vendor == "0x10de" {
            summary.has_nvidia = true;
            if driver.as_deref() == Some("nvidia") {
                summary.nvidia_bound = true;
            }
            if read_sysfs_trimmed(&path.join("power/runtime_status"))
                .as_deref()
                .is_some_and(is_sleeping_status)
            {
                summary.nvidia_sleeping = true;
            }
        } else if is_virtual_vendor(&vendor)
            || driver.as_deref().is_some_and(is_virtual_driver)
        {
            summary.has_virtual = true;
        }
    }
    summary
}

fn is_char_node(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|m| m.file_type().is_char_device())
}

fn preflight_with(
    pci_dir: &Path,
    nvidia_module: &Path,
    dev_ctl: &Path,
    dev_gpu0: &Path,
    smi_installed: bool,
    is_root: bool,
) -> Preflight {
    let summary = inspect_pci_dir(pci_dir);
    if !summary.has_nvidia {
        return Preflight::NoNvidia {
            virtual_graphics: summary.has_virtual,
        };
    }
    if summary.nvidia_sleeping {
        return Preflight::Unavailable(GpuUnavailable::Sleeping);
    }
    let module_loaded = fs::symlink_metadata(nvidia_module).is_ok_and(|m| m.is_dir());
    if !module_loaded || !summary.nvidia_bound {
        return Preflight::Unavailable(GpuUnavailable::DriverUnbound);
    }
    if !is_char_node(dev_ctl) || !is_char_node(dev_gpu0) {
        return Preflight::Unavailable(GpuUnavailable::NodesMissing);
    }
    if is_root {
        return Preflight::Unavailable(GpuUnavailable::RootUser);
    }
    if !smi_installed {
        return Preflight::Unavailable(GpuUnavailable::ToolMissing);
    }
    Preflight::Ready
}

pub fn preflight() -> Preflight {
    preflight_with(
        Path::new("/sys/bus/pci/devices"),
        Path::new("/sys/module/nvidia"),
        Path::new("/dev/nvidiactl"),
        Path::new("/dev/nvidia0"),
        commands::installed(NVIDIA_SMI_PATH),
        commands::is_root(),
    )
}

fn parse_mib_u64(raw: &str) -> Result<u64, ProbeError> {
    let s = raw.trim();
    if s.is_empty() || !s.bytes().all(|b| b.is_ascii_digit()) {
        return Err(ProbeError::Malformed);
    }
    let value = s.parse::<u64>().map_err(|_| ProbeError::Malformed)?;
    if value > MAX_VRAM_MIB || value.checked_mul(1024 * 1024).is_none() {
        return Err(ProbeError::Malformed);
    }
    Ok(value)
}

fn parse_optional_utilization(raw: &str) -> Result<Option<u8>, ProbeError> {
    let s = raw.trim();
    if s.is_empty() {
        return Err(ProbeError::Malformed);
    }
    if matches!(
        s,
        "[N/A]" | "N/A" | "[Not Supported]" | "Not Supported" | "[Unknown Error]"
    ) {
        return Ok(None);
    }
    if !s.bytes().all(|b| b.is_ascii_digit()) {
        return Err(ProbeError::Malformed);
    }
    let value = s.parse::<u8>().map_err(|_| ProbeError::Malformed)?;
    if value > 100 {
        return Err(ProbeError::Malformed);
    }
    Ok(Some(value))
}

pub fn parse_bounded_output(raw: &str, max_bytes: usize) -> Result<GpuSample, ProbeError> {
    if raw.len() > max_bytes {
        return Err(ProbeError::Truncated);
    }
    parse_nvidia_output(raw)
}

pub fn parse_nvidia_output(raw: &str) -> Result<GpuSample, ProbeError> {
    let mut lines = raw.lines().map(str::trim).filter(|l| !l.is_empty());
    let Some(line) = lines.next() else {
        return Err(ProbeError::Malformed);
    };
    if lines.next().is_some() {
        return Err(ProbeError::Malformed);
    }
    let cols: Vec<&str> = line.split(',').collect();
    if !(2..=3).contains(&cols.len()) {
        return Err(ProbeError::Malformed);
    }
    let total_mib = parse_mib_u64(cols[0])?;
    let used_mib = parse_mib_u64(cols[1])?;
    if total_mib == 0 || used_mib > total_mib {
        return Err(ProbeError::Malformed);
    }
    let free_mib = total_mib
        .checked_sub(used_mib)
        .ok_or(ProbeError::Malformed)?;
    let utilization_pct = match cols.get(2) {
        Some(raw_util) => parse_optional_utilization(raw_util)?,
        None => None,
    };
    Ok(GpuSample {
        total_mib,
        used_mib,
        free_mib,
        utilization_pct,
    })
}

/// Runs preflight and, only when safe and ready, queries NVIDIA GPU 0 once.
pub fn sample_gpu(cancel: &AtomicBool) -> ProbeOutcome {
    if cancel.load(Ordering::Relaxed) {
        return ProbeOutcome::Error(ProbeError::Cancelled);
    }
    match preflight() {
        Preflight::NoNvidia { virtual_graphics } => ProbeOutcome::NoNvidia { virtual_graphics },
        Preflight::Unavailable(reason) => ProbeOutcome::Unavailable(reason),
        Preflight::Ready => {
            if cancel.load(Ordering::Relaxed) {
                return ProbeOutcome::Error(ProbeError::Cancelled);
            }
            match commands::nvidia_memory(cancel) {
                Ok(raw) => {
                    if cancel.load(Ordering::Relaxed) {
                        return ProbeOutcome::Error(ProbeError::Cancelled);
                    }
                    match parse_bounded_output(&raw, NVIDIA_OUTPUT_LIMIT as usize) {
                        Ok(sample) => ProbeOutcome::Sample(sample),
                        Err(err) => ProbeOutcome::Error(err),
                    }
                }
                Err(Missing::Absent) => ProbeOutcome::Unavailable(GpuUnavailable::ToolMissing),
                Err(Missing::Timeout) => {
                    if cancel.load(Ordering::Relaxed) {
                        ProbeOutcome::Error(ProbeError::Cancelled)
                    } else {
                        ProbeOutcome::Error(ProbeError::Timeout)
                    }
                }
                Err(Missing::Invalid) => ProbeOutcome::Error(ProbeError::Truncated),
                Err(Missing::Access | Missing::NotRunning) => ProbeOutcome::Error(ProbeError::Access),
            }
        }
    }
}

pub fn format_commas(value: u64) -> String {
    let digits = value.to_string();
    let mut out = String::with_capacity(digits.len() + digits.len() / 3);
    for (idx, ch) in digits.chars().enumerate() {
        if idx > 0 && (digits.len() - idx) % 3 == 0 {
            out.push(',');
        }
        out.push(ch);
    }
    out
}

pub fn format_mib(mib: u64) -> String {
    format!("{} MiB", format_commas(mib))
}

pub fn format_gib(mib: u64) -> String {
    format!("{:.2} GiB", mib as f64 / 1024.0)
}

pub fn format_mib_gib(mib: u64) -> String {
    format!("{} ({})", format_gib(mib), format_mib(mib))
}

pub fn format_signed_mib_gib(diff_mib: i128) -> String {
    if diff_mib == 0 {
        return "0.00 GiB (0 MiB)".into();
    }
    let sign = if diff_mib > 0 { "+" } else { "-" };
    let mag = diff_mib.unsigned_abs();
    let mib_u64 = u64::try_from(mag).unwrap_or(u64::MAX);
    format!(
        "{sign}{:.2} GiB ({sign}{} MiB)",
        mag as f64 / 1024.0,
        format_commas(mib_u64)
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn valid_nvidia_samples() {
        let s = parse_nvidia_output("16303, 1420, 4\n").unwrap();
        assert_eq!(s.total_mib, 16303);
        assert_eq!(s.used_mib, 1420);
        assert_eq!(s.free_mib, 14883);
        assert_eq!(s.utilization_pct, Some(4));

        let na_util = parse_nvidia_output("8192, 0, [N/A]").unwrap();
        assert_eq!(na_util.total_mib, 8192);
        assert_eq!(na_util.used_mib, 0);
        assert_eq!(na_util.free_mib, 8192);
        assert_eq!(na_util.utilization_pct, None);

        let two_cols = parse_nvidia_output("12288, 6144").unwrap();
        assert_eq!(two_cols.free_mib, 6144);
        assert_eq!(two_cols.utilization_pct, None);
    }

    #[test]
    fn malformed_outputs_rejected() {
        for bad in [
            "",
            "   \n",
            "NVIDIA GeForce RTX 5060 Ti",
            "16303 MiB, 1420 MiB, 4%",
            "16303.5, 1420, 4",
            "-100, 50, 1",
            "0, 0, 0",
            "8192, 9000, 10",
            "8192, 1024, 101",
            "8192, 1024, busy",
        ] {
            assert_eq!(
                parse_nvidia_output(bad),
                Err(ProbeError::Malformed),
                "expected malformed for {bad:?}"
            );
        }
    }

    #[test]
    fn extra_values_and_extra_lines_rejected() {
        assert_eq!(
            parse_nvidia_output("16303, 1420, 4, 99"),
            Err(ProbeError::Malformed)
        );
        assert_eq!(
            parse_nvidia_output("16303, 1420, 4\n8192, 512, 1\n"),
            Err(ProbeError::Malformed)
        );
    }

    #[test]
    fn missing_counters_rejected() {
        for bad in [
            "16303",
            "16303, ",
            ", 1420, 4",
            "[N/A], 1420, 4",
            "16303, [N/A], 4",
            "16303, 1420, ",
        ] {
            assert_eq!(
                parse_nvidia_output(bad),
                Err(ProbeError::Malformed),
                "expected missing counter failure for {bad:?}"
            );
        }
    }

    #[test]
    fn overflow_rejected_and_diff_safe() {
        assert_eq!(
            parse_nvidia_output("18446744073709551616, 100, 0"),
            Err(ProbeError::Malformed)
        );
        assert_eq!(
            parse_nvidia_output("18446744073709551615, 100, 0"),
            Err(ProbeError::Malformed)
        );
        assert_eq!(
            parse_nvidia_output("17000000, 100, 0"),
            Err(ProbeError::Malformed)
        );

        let low = GpuSample {
            total_mib: MAX_VRAM_MIB,
            used_mib: 0,
            free_mib: MAX_VRAM_MIB,
            utilization_pct: None,
        };
        let high = GpuSample {
            total_mib: MAX_VRAM_MIB,
            used_mib: MAX_VRAM_MIB,
            free_mib: 0,
            utilization_pct: None,
        };
        let cmp = BaselineComparison::between(low, high);
        assert_eq!(
            cmp,
            BaselineComparison::SameCapacity(BaselineDiff {
                baseline_free_mib: MAX_VRAM_MIB,
                current_free_mib: 0,
                used_diff_mib: MAX_VRAM_MIB as i128,
                free_diff_mib: -(MAX_VRAM_MIB as i128),
            })
        );
    }

    #[test]
    fn truncation_rejected() {
        let oversized = format!("16303, 1420, 4{}", " ".repeat(5000));
        assert_eq!(
            parse_bounded_output(&oversized, NVIDIA_OUTPUT_LIMIT as usize),
            Err(ProbeError::Truncated)
        );
        assert!(parse_bounded_output("16303, 1420, 4\n", NVIDIA_OUTPUT_LIMIT as usize).is_ok());
    }

    #[test]
    fn over_budget_targets() {
        let sample = parse_nvidia_output("16303, 9216, 42").unwrap();
        let light = sample.assess_target(LIGHT_TARGET_MIB);
        assert!(light.over_budget);
        assert_eq!(light.delta, TargetDelta::Above { over_mib: 1024 });
        assert_eq!(light.physical_shortfall_mib, None);

        let full = sample.assess_target(FULL_TARGET_MIB);
        assert!(!full.over_budget);
        assert_eq!(
            full.delta,
            TargetDelta::Below {
                remaining_mib: 3072
            }
        );
        assert_eq!(full.physical_shortfall_mib, None);
    }

    #[test]
    fn small_device_reports_physical_shortfall_separately() {
        let sample = parse_nvidia_output("6144, 2048, 12").unwrap();
        assert_eq!(sample.free_mib, 4096);

        let light = sample.assess_target(LIGHT_TARGET_MIB);
        assert!(!light.over_budget);
        assert_eq!(
            light.delta,
            TargetDelta::Below {
                remaining_mib: 6144
            }
        );
        assert_eq!(light.physical_shortfall_mib, Some(2048));

        let full = sample.assess_target(FULL_TARGET_MIB);
        assert!(!full.over_budget);
        assert_eq!(full.physical_shortfall_mib, Some(6144));
    }

    #[test]
    fn no_gpu_and_virtual_graphics_preflight() {
        let dir = tempfile::tempdir().unwrap();
        let pci = dir.path().join("pci");
        fs::create_dir(&pci).unwrap();

        // Empty PCI tree -> no NVIDIA, not virtual.
        assert_eq!(
            preflight_with(
                &pci,
                &dir.path().join("mod"),
                &dir.path().join("ctl"),
                &dir.path().join("gpu0"),
                true,
                false
            ),
            Preflight::NoNvidia {
                virtual_graphics: false
            }
        );

        // Virtio virtual display adapter -> virtual_graphics = true.
        let virtio = pci.join("0000:00:02.0");
        fs::create_dir(&virtio).unwrap();
        fs::write(virtio.join("class"), "0x030000\n").unwrap();
        fs::write(virtio.join("vendor"), "0x1af4\n").unwrap();
        assert_eq!(
            preflight_with(
                &pci,
                &dir.path().join("mod"),
                &dir.path().join("ctl"),
                &dir.path().join("gpu0"),
                true,
                false
            ),
            Preflight::NoNvidia {
                virtual_graphics: true
            }
        );
    }

    #[test]
    fn sleeping_and_unbound_nvidia_preflight() {
        let dir = tempfile::tempdir().unwrap();
        let pci = dir.path().join("pci");
        let gpu = pci.join("0000:01:00.0");
        fs::create_dir_all(gpu.join("power")).unwrap();
        fs::write(gpu.join("class"), "0x030000\n").unwrap();
        fs::write(gpu.join("vendor"), "0x10de\n").unwrap();
        fs::write(gpu.join("power/runtime_status"), "suspended\n").unwrap();

        assert_eq!(
            preflight_with(
                &pci,
                &dir.path().join("mod"),
                &dir.path().join("ctl"),
                &dir.path().join("gpu0"),
                true,
                false
            ),
            Preflight::Unavailable(GpuUnavailable::Sleeping)
        );

        // Active power state but driver unbound -> DriverUnbound.
        fs::write(gpu.join("power/runtime_status"), "active\n").unwrap();
        assert_eq!(
            preflight_with(
                &pci,
                &dir.path().join("mod"),
                &dir.path().join("ctl"),
                &dir.path().join("gpu0"),
                true,
                false
            ),
            Preflight::Unavailable(GpuUnavailable::DriverUnbound)
        );
    }

    #[test]
    fn baseline_reset_recomputes_history_and_tracks_sequence() {
        let mut session = GraphicsSession::default();
        let s1 = GpuSample {
            total_mib: 16384,
            used_mib: 1024,
            free_mib: 15360,
            utilization_pct: Some(2),
        };
        let s2 = GpuSample {
            total_mib: 16384,
            used_mib: 1024,
            free_mib: 15360,
            utilization_pct: Some(3),
        };
        let s3 = GpuSample {
            total_mib: 16384,
            used_mib: 4096,
            free_mib: 12288,
            utilization_pct: Some(15),
        };

        session.record_outcome(ProbeOutcome::Sample(s1), "10h 00m 01s".into());
        session.record_outcome(ProbeOutcome::Sample(s2), "10h 00m 02s".into());
        session.record_outcome(ProbeOutcome::Sample(s3), "10h 00m 03s".into());

        // Only sequence 1 is Baseline; equal sample 2 is Unchanged, not Baseline.
        assert_eq!(session.history[2].sequence, 1);
        assert_eq!(session.history[2].relation, HistoryRelation::Baseline);
        assert_eq!(session.history[1].sequence, 2);
        assert_eq!(session.history[1].relation, HistoryRelation::Unchanged);
        assert_eq!(session.history[0].sequence, 3);
        assert_eq!(session.history[0].relation, HistoryRelation::Delta(3072));

        // Resetting baseline to sample 3 recomputes older history entries against sample 3.
        session.reset_baseline();
        assert_eq!(session.baseline.as_ref().unwrap().sequence, 3);
        assert_eq!(session.history[0].relation, HistoryRelation::Baseline);
        assert_eq!(session.history[1].relation, HistoryRelation::Delta(-3072));
        assert_eq!(session.history[2].relation, HistoryRelation::Delta(-3072));
        assert_eq!(
            session.baseline_comparison(),
            Some(BaselineComparison::SameCapacity(BaselineDiff {
                baseline_free_mib: 12288,
                current_free_mib: 12288,
                used_diff_mib: 0,
                free_diff_mib: 0,
            }))
        );

        // Changed total capacity must not compute a delta against the old baseline.
        let different_cap = GpuSample {
            total_mib: 8192,
            used_mib: 4096,
            free_mib: 4096,
            utilization_pct: None,
        };
        session.record_outcome(ProbeOutcome::Sample(different_cap), "10h 00m 04s".into());
        assert_eq!(session.history[0].relation, HistoryRelation::CapacityChanged);
        assert_eq!(
            session.baseline_comparison(),
            Some(BaselineComparison::CapacityChanged {
                baseline_total_mib: 16384,
                current_total_mib: 8192,
            })
        );

        // Resetting baseline on the new capacity marks older 16 GiB entries as CapacityChanged.
        session.reset_baseline();
        assert_eq!(session.history[0].relation, HistoryRelation::Baseline);
        assert_eq!(session.history[1].relation, HistoryRelation::CapacityChanged);
        assert_eq!(session.history[2].relation, HistoryRelation::CapacityChanged);

        // History remains capped at MAX_HISTORY.
        for i in 0..6u64 {
            let s = GpuSample {
                total_mib: 8192,
                used_mib: 1024 + i * 256,
                free_mib: 8192 - (1024 + i * 256),
                utilization_pct: None,
            };
            session.record_outcome(ProbeOutcome::Sample(s), format!("10h 01m 0{i}s"));
        }
        assert_eq!(session.history.len(), MAX_HISTORY);

        session.clear_samples();
        assert!(session.baseline.is_none());
        assert!(session.history.is_empty());
    }

    #[test]
    fn formatting_has_no_colons_or_semicolons() {
        let a = format_mib_gib(8192);
        let b = format_signed_mib_gib(3840);
        let c = format_signed_mib_gib(-512);
        let d = format_signed_mib_gib(0);
        for s in [&a, &b, &c, &d] {
            assert!(!s.contains(':') && !s.contains(';'), "unexpected punctuation in {s}");
        }
        assert_eq!(a, "8.00 GiB (8,192 MiB)");
        assert_eq!(b, "+3.75 GiB (+3,840 MiB)");
        assert_eq!(c, "-0.50 GiB (-512 MiB)");
        assert_eq!(d, "0.00 GiB (0 MiB)");
    }
}
