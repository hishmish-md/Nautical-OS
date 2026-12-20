//! Keep the installer choice, validated model inventory and live server separate.
//! A marker alone cannot establish that inference works or that a model was trained.
use std::{
    env, fs,
    path::{Path, PathBuf},
    time::Instant,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Profile {
    Light,
    Full,
    None,
    Unknown,
}

#[derive(Clone, Debug)]
pub struct Install {
    pub profile: Profile,
    pub fine_tuned: Option<bool>,
    pub files_found: bool,
}

fn bounded_file(path: &Path) -> Option<String> {
    let metadata = fs::metadata(path).ok()?;
    if !metadata.is_file() || metadata.len() > 64 * 1024 {
        return None;
    }
    fs::read_to_string(path).ok()
}
impl Install {
    pub fn system() -> Self {
        let dir = env::var_os("NAUTICAL_MODEL_DIR")
            .map(PathBuf::from)
            .filter(|v| v.is_absolute())
            .unwrap_or_else(|| PathBuf::from("/var/lib/nautical/models"));
        Self::load(Path::new("/etc/nautical/model-profile"), &dir)
    }
    fn load(marker: &Path, root: &Path) -> Self {
        let profile = match bounded_file(marker).as_deref().map(str::trim) {
            Some("light") => Profile::Light,
            Some("full") => Profile::Full,
            Some("none") => Profile::None,
            _ => Profile::Unknown,
        };
        let fine_tuned = bounded_file(&root.join("full/nautical-model.json"))
            .and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok())
            .and_then(|data| data.get("fine_tuned")?.as_bool());
        let files_found = match profile {
            Profile::Light | Profile::Full => {
                let name = if profile == Profile::Light {
                    "light"
                } else {
                    "full"
                };
                root.join(name).join("config.json").is_file()
                    || root.join(format!("{name}.gguf")).is_file()
            }
            _ => false,
        };
        Self {
            profile,
            fine_tuned,
            files_found,
        }
    }
    pub fn title(&self) -> &'static str {
        match self.profile {
            Profile::Light => "Light installation",
            Profile::Full if self.fine_tuned == Some(false) => "Full installation · upstream Qwen",
            Profile::Full => "Full installation",
            Profile::None => "No bundled model",
            Profile::Unknown => "Local model setup",
        }
    }
    pub fn intro(&self) -> &'static str {
        match (self.profile, self.files_found, self.fine_tuned) {
            (Profile::Light | Profile::Full, false, _) => {
                "The selected model files appear to be missing. Check Models for details."
            }
            (Profile::Light, true, _) => {
                "Open Models to check whether Light can run on this computer."
            }
            (Profile::Full, true, Some(false)) => {
                "This is stock Qwen without a Nautical fine-tune. Start it when you need it."
            }
            (Profile::Full, true, _) => {
                "The larger model needs more VRAM. Start it in Models when you need it."
            }
            (Profile::None, _, _) => {
                "Pull a Nautical model from Hugging Face, connect your own local engine, or use offline tools."
            }
            (Profile::Unknown, _, _) => {
                "Pull from Hugging Face, import a local file, or connect your own engine."
            }
        }
    }
    pub fn setup(&self) -> &'static str {
        match self.profile {
            Profile::Light => {
                "The installer selected Light for lower VRAM use. Starting a model is optional."
            }
            Profile::Full if self.fine_tuned == Some(false) => {
                "The installer selected stock Qwen without a Nautical fine-tune. For general conversation, enable Chat only in Settings."
            }
            Profile::Full if self.fine_tuned == Some(true) => {
                "The Full manifest marks the model as fine-tuned. This larger model needs more VRAM. Start it only when needed."
            }
            Profile::Full => {
                "Full was selected for higher VRAM systems. The manifest does not confirm a fine-tune."
            }
            Profile::None => {
                "No model was preinstalled in this image. Download a model from Hugging Face below, import a local GGUF, or connect another loopback engine."
            }
            Profile::Unknown => {
                "No installer profile is recorded. Pull from Hugging Face, import a local model, or connect another loopback engine."
            }
        }
    }
    /// Adding a component leaves the install-time profile alone. Refresh the
    /// guidance from the current inventory so later additions stay visible.
    pub fn guide(&self, available: &Inventory) -> ModelGuide {
        let registered = !available.choices.is_empty()
            && matches!(self.profile, Profile::None | Profile::Unknown);
        let stock = self.fine_tuned == Some(false)
            && (self.profile == Profile::Full
                || available.choices.iter().any(|c| c.target == Target::Full));
        let (title, mut detail) = if registered {
            (
                "Available models",
                String::from("Select a local model and choose Check launch before starting it."),
            )
        } else {
            (self.title(), self.setup().to_owned())
        };
        if stock && self.profile != Profile::Full {
            detail.push_str(" Full uses upstream Qwen without a Nautical fine-tune. For general conversation, enable Chat only in Settings.");
        }
        ModelGuide {
            title,
            detail,
            show_settings: stock,
        }
    }

    pub fn preferred(&self) -> Option<&'static str> {
        match self.profile {
            Profile::Light => Some("light"),
            Profile::Full => Some("full"),
            _ => None,
        }
    }
}

pub struct ModelGuide {
    pub title: &'static str,
    pub detail: String,
    pub show_settings: bool,
}

#[derive(Clone, Debug, PartialEq, serde::Deserialize)]
pub struct CatalogEntry {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub description: String,
    pub repo: String,
    pub file: String,
    #[serde(default)]
    pub revision: String,
    #[serde(default)]
    pub size_gib: Option<f64>,
    #[serde(default)]
    pub recommended_vram_gib: Option<u32>,
    #[serde(default)]
    pub installed: bool,
    #[serde(default)]
    pub installed_alias: Option<String>,
    #[serde(default)]
    pub can_update: bool,
}

#[derive(Debug, PartialEq)]
pub enum CatalogAction {
    Select(String),
    Pull(Vec<String>),
}

impl CatalogEntry {
    pub const UNAVAILABLE: &'static str = "No download catalog available. Check nautical-model catalog or choose a local file in Models.";

    pub fn parse_json(raw: &str) -> Option<Vec<Self>> {
        #[derive(serde::Deserialize)]
        struct Wrapper {
            models: Vec<CatalogEntry>,
        }
        serde_json::from_str::<Wrapper>(raw).ok().map(|w| w.models)
    }

    pub fn summary_line(&self) -> String {
        let size = self
            .size_gib
            .map(|s| format!("{s:.2} GiB"))
            .unwrap_or_else(|| "GGUF".into());
        let mut line = format!("{} · {size} · {}", self.repo, self.description);
        if self.installed
            && let Some(alias) = self.installed_alias.as_deref().filter(|a| valid_alias(a))
        {
            line.push_str(&format!(" · Installed as {alias}"));
        }
        line
    }

    pub fn button_label(&self) -> &'static str {
        match (self.installed, self.can_update) {
            (false, _) => "Download",
            (true, true) => "Update",
            (true, false) => "Select installed",
        }
    }

    pub fn action(&self) -> Option<CatalogAction> {
        if !valid_alias(&self.id) {
            return None;
        }
        let mut args = vec!["pull".into(), self.id.clone(), "--set-default".into()];
        if self.installed {
            let alias = self.installed_alias.as_deref().filter(|a| valid_alias(a))?;
            if !self.can_update {
                return Some(CatalogAction::Select(alias.to_owned()));
            }
            args.extend(["--name".into(), alias.to_owned()]);
        }
        Some(CatalogAction::Pull(args))
    }
}

pub fn valid_hf_repo(raw: &str) -> bool {
    let trimmed = raw
        .trim()
        .strip_prefix("https://huggingface.co/")
        .unwrap_or(raw.trim())
        .trim_end_matches('/');
    let mut parts = trimmed.split('/');
    let (Some(a), Some(b), None) = (parts.next(), parts.next(), parts.next()) else {
        return false;
    };
    [a, b].into_iter().all(|seg| {
        !seg.is_empty()
            && seg != "."
            && seg != ".."
            && seg
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c))
    })
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Target {
    Light,
    Full,
    Custom(String),
}
impl Target {
    pub fn name(&self) -> &str {
        match self {
            Self::Light => "light",
            Self::Full => "full",
            Self::Custom(name) => name,
        }
    }
    pub fn flag(&self) -> &str {
        match self {
            Self::Light => "light",
            Self::Full => "full",
            Self::Custom(_) => "custom",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Choice {
    pub target: Target,
    pub gguf: bool,
    pub hf: bool,
    pub default: bool,
    pub hf_source: Option<String>,
}

impl Choice {
    pub fn label(&self) -> String {
        let name = match &self.target {
            Target::Light => "Light".to_string(),
            Target::Full => "Full".to_string(),
            Target::Custom(alias) => format!("Custom · {alias}"),
        };
        let kind = match (self.gguf, self.hf) {
            (true, true) => "HF + GGUF",
            (true, false) => "GGUF",
            _ => "Hugging Face",
        };
        format!("{name}  ·  {kind}")
    }
}

#[derive(Default, Debug)]
pub struct Inventory {
    pub choices: Vec<Choice>,
    nvidia: Option<bool>,
    vllm_gpu: bool,
    vllm_cpu: bool,
    llama: bool,
    pub llama_gpu: bool,
    pub recognized: bool,
    pub broken: bool,
}

pub fn valid_alias(name: &str) -> bool {
    crate::state::is_project(name)
        && !name.starts_with(['.', '-'])
        && !matches!(name, "light" | "full" | "custom" | "none")
}

pub fn field<'a>(text: &'a str, key: &str) -> Option<&'a str> {
    text.lines()
        .filter_map(|line| line.split_once(':'))
        .find(|(k, _)| k.trim() == key)
        .map(|(_, value)| value.trim())
}
impl Inventory {
    pub fn parse(text: &str) -> Self {
        let mut out = Self::default();
        let mut section = "";
        let mut target = None;
        let mut source_index: Option<usize> = None;
        for raw in text.lines() {
            let line = raw.trim();
            if matches!(line, "MODELS" | "CUSTOM MODELS" | "PROVIDERS") {
                section = line;
                target = None;
                source_index = None;
                if line == "MODELS" {
                    out.recognized = true;
                }
                continue;
            }
            match section {
                "MODELS" => {
                    if matches!(line, "light" | "light [active]" | "full" | "full [active]") {
                        target = Some(if line.starts_with("light") {
                            Target::Light
                        } else {
                            Target::Full
                        });
                        continue;
                    }
                    let Some(target) = target.as_ref() else {
                        continue;
                    };
                    let Some((kind, rest)) = line.split_once(':') else {
                        continue;
                    };
                    if !matches!(kind, "hf" | "gguf") {
                        continue;
                    }
                    let Some((_, result)) = rest.rsplit_once(" -> ") else {
                        continue;
                    };
                    if result.starts_with("invalid") {
                        out.broken = true;
                    }
                    if !result.starts_with("present") {
                        continue;
                    }
                    if let Some(item) = out.choices.iter_mut().find(|model| &model.target == target)
                    {
                        item.hf |= kind == "hf";
                        item.gguf |= kind == "gguf";
                    } else {
                        out.choices.push(Choice {
                            target: target.clone(),
                            hf: kind == "hf",
                            gguf: kind == "gguf",
                            default: false,
                            hf_source: None,
                        });
                    }
                }
                "CUSTOM MODELS" => {
                    if raw.starts_with("    ") {
                        if let Some(src) = line.strip_prefix("source:")
                            && let Some(index) = source_index.take()
                        {
                            out.choices[index].hf_source = Some(src.trim().to_owned());
                        }
                        continue;
                    }
                    // A skipped or missing alias still owns its following metadata.
                    source_index = None;
                    let Some((name, rest)) = line.split_once(' ') else {
                        continue;
                    };
                    if !valid_alias(name) || !raw.starts_with("  ") {
                        continue;
                    }
                    let Some((tags, format)) = rest.split_once('(') else {
                        continue;
                    };
                    if tags.contains("missing") {
                        out.broken = true;
                        continue;
                    }
                    let gguf = format.starts_with("gguf,");
                    if !gguf && !format.starts_with("hf,") && !format.starts_with("huggingface,") {
                        continue;
                    }
                    source_index = Some(out.choices.len());
                    out.choices.push(Choice {
                        target: Target::Custom(name.into()),
                        hf: !gguf,
                        gguf,
                        default: tags.contains("default"),
                        hf_source: None,
                    });
                }
                "PROVIDERS" => {
                    if let Some((provider, state)) = line.split_once(':') {
                        let status = state.split_ascii_whitespace().next();
                        match provider {
                            "nvidia_gpu" => {
                                out.nvidia = match status {
                                    Some("detected") => Some(true),
                                    Some("none") => Some(false),
                                    _ => None,
                                }
                            }
                            "vllm-gpu" => out.vllm_gpu = status == Some("available"),
                            "vllm-cpu" => out.vllm_cpu = status == Some("available"),
                            "llama-server" => out.llama = status == Some("available"),
                            "llama_gpu" => out.llama_gpu = status == Some("available"),
                            _ => {}
                        }
                    }
                }
                _ => {}
            }
        }
        out
    }
    fn gpu_possible(&self) -> bool {
        // Older manager versions may list the runtime without a hardware row.
        // Let Check launch decide unless the GPU is explicitly absent.
        self.vllm_gpu && self.nvidia != Some(false)
    }

    pub fn prefer_gguf(&self, item: &Choice) -> bool {
        item.gguf && (!item.hf || (!self.gpu_possible() && !self.vllm_cpu))
    }

    pub fn launch_hint(&self, item: &Choice, provider: u32) -> Result<&'static str, &'static str> {
        let gguf = item.gguf && self.llama;
        let gpu = item.hf && self.gpu_possible();
        let cpu_hf = item.hf && self.vllm_cpu;
        match provider {
            3 if gguf && self.llama_gpu => Ok(
                "GGUF will offload layers to your GPU via Vulkan when available. Choose Check launch before starting.",
            ),
            3 if gguf => Ok(
                "GGUF will use llama-server (GPU when Vulkan/CUDA is available, otherwise CPU). Choose Check launch before starting.",
            ),
            3 if !item.gguf => Err(
                "This model has no GGUF file. Choose a vLLM provider in Launch options or import/pull a GGUF model.",
            ),
            3 => Err("This GGUF needs llama-server. Install it before starting the model."),
            4 if gguf => Ok(
                "GGUF is set to CPU-only mode (--n-gpu-layers 0). Choose Check launch before starting.",
            ),
            4 if !item.gguf => Err(
                "This model has no GGUF file. Choose a vLLM provider in Launch options or import/pull a GGUF model.",
            ),
            4 => Err("This GGUF needs llama-server. Install it before starting the model."),
            1 if !gpu && gguf => Err(
                "vLLM GPU inference is unavailable. Choose GGUF · Auto (GPU/CPU) in Launch options.",
            ),
            1 if !gpu && cpu_hf => Err(
                "GPU inference is unavailable. Choose vLLM · CPU in Launch options and check compatibility.",
            ),
            2 if !cpu_hf && gguf => Err(
                "The vLLM CPU runtime is unavailable. Choose GGUF · Auto (GPU/CPU) in Launch options.",
            ),
            2 if !cpu_hf => Err(
                "The vLLM CPU runtime is unavailable. Choose the configured provider or pull/import a GGUF file.",
            ),
            0 if gguf || gpu || cpu_hf => {
                Ok("Choose Check launch to verify the selected files and runtime before starting.")
            }
            1 if gpu => Ok("Choose Check launch to verify GPU compatibility and available memory."),
            2 if cpu_hf => {
                Ok("Choose Check launch to verify that the model supports CPU inference.")
            }
            _ if self.nvidia == Some(false) => Err(
                "No NVIDIA GPU was detected. Pull or import a GGUF model for Vulkan/CPU inference below.",
            ),
            _ => Err("Hugging Face models need vLLM, or pull a GGUF model below for llama-server."),
        }
    }

    pub fn preferred(&self, preferred: Option<&str>) -> usize {
        self.choices
            .iter()
            .position(|c| Some(c.target.name()) == preferred)
            .or_else(|| self.choices.iter().position(|c| c.default))
            .unwrap_or_default()
    }
}

#[derive(Debug, PartialEq)]
pub enum Server {
    Running,
    Starting,
    Stopped,
    Failed,
    Unknown,
}

impl Server {
    pub fn parse(raw: &str) -> Self {
        match field(raw, "state") {
            Some("running") if field(raw, "health") == Some("ready") => Self::Running,
            Some("starting") => Self::Starting,
            Some("stopped" | "stopped (no-ai)") => Self::Stopped,
            Some("failed") => Self::Failed,
            _ => Self::Unknown,
        }
    }
    pub fn title(&self) -> &'static str {
        match self {
            Self::Running => "Running",
            Self::Starting => "Starting",
            Self::Stopped => "Stopped",
            Self::Failed => "Start failed",
            Self::Unknown => "Status unknown",
        }
    }
    pub fn active(&self) -> bool {
        matches!(self, Self::Running | Self::Starting)
    }
    pub fn detail(&self, status: &str) -> String {
        match self {
            Self::Stopped => "No local model is running.".to_string(),
            Self::Failed => {
                "Open Server details for the service diagnostic. Review Launch options and choose Check launch before retrying."
                    .to_string()
            }
            Self::Unknown => "Could not confirm whether a model is running.".to_string(),
            Self::Running | Self::Starting => {
                let mode = field(status, "mode").unwrap_or("unknown model");
                let provider = field(status, "provider").unwrap_or("unknown provider");
                let origin = if field(status, "fine_tuned") == Some("false") {
                    " · no fine-tune confirmed"
                } else {
                    ""
                };
                let idle = field(status, "idle_remaining_seconds")
                    .and_then(|v| v.parse::<u32>().ok())
                    .map(|v| format!(" · idle unload in {} min", v.div_ceil(60)))
                    .unwrap_or_default();
                format!("{mode} · {provider}{origin}{idle}")
            }
        }
    }
}

// Only an explicit Start creates a follow-up window. The status command is
// read-only, and the next read is measured from the previous completion.
pub struct Launch {
    target: String,
    started: Instant,
    next: Option<u64>,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Progress {
    Preparing,
    Waiting,
    Check,
    Expired,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    Ready,
    DifferentModel,
    Failed,
    Stopped,
    Unknown,
}

impl Launch {
    const LIMIT: u64 = 300;
    const INTERVAL: u64 = 5;
    pub fn new(target: &Target) -> Self {
        let target = match target {
            Target::Custom(name) => format!("custom:{name}"),
            other => other.name().to_owned(),
        };
        Self {
            target,
            started: Instant::now(),
            next: None,
        }
    }

    pub fn elapsed(&self) -> u64 {
        self.started.elapsed().as_secs()
    }

    pub fn submitted(&mut self) {
        self.next = Some(0);
    }

    pub fn progress(&self, seconds: u64) -> Progress {
        if seconds >= Self::LIMIT {
            return Progress::Expired;
        }
        match self.next {
            None => Progress::Preparing,
            Some(at) if seconds >= at => Progress::Check,
            Some(_) => Progress::Waiting,
        }
    }

    pub fn observe(&mut self, server: &Server, raw: &str, seconds: u64) -> Option<Outcome> {
        Some(match server {
            Server::Failed => Outcome::Failed,
            Server::Stopped => Outcome::Stopped,
            Server::Unknown => Outcome::Unknown,
            Server::Starting | Server::Running => match field(raw, "mode") {
                None | Some("unknown" | "") => Outcome::Unknown,
                Some(mode) if mode != self.target => Outcome::DifferentModel,
                Some(_) if *server == Server::Running => Outcome::Ready,
                Some(_) => {
                    self.next = Some(seconds.saturating_add(Self::INTERVAL));
                    return None;
                }
            },
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn model_picker_uses_the_controller_catalog() {
        assert!(CatalogEntry::parse_json("{}").is_none());
        assert!(
            CatalogEntry::parse_json(r#"{"models":[]}"#)
                .unwrap()
                .is_empty()
        );
        let entries = CatalogEntry::parse_json(
            r#"{"models":[{"name":"Small","id":"small",
            "file":"small.gguf","repo":"owner/gguf","revision":"custom","size_gib":3.06,
            "description":"Check terms.","installed":true}]}"#,
        )
        .unwrap();
        assert!(entries[0].installed);
        assert_eq!(entries[0].revision, "custom");
        assert_eq!(
            entries[0].summary_line(),
            "owner/gguf · 3.06 GiB · Check terms."
        );
        let mut entry = entries[0].clone();
        assert!(entry.action().is_none());
        entry.installed_alias = Some("trial".into());
        assert_eq!(entry.button_label(), "Select installed");
        assert_eq!(entry.action(), Some(CatalogAction::Select("trial".into())));
        assert!(entry.summary_line().contains("Installed as trial"));
        entry.can_update = true;
        assert_eq!(entry.button_label(), "Update");
        let Some(CatalogAction::Pull(args)) = entry.action() else {
            panic!("expected a managed update");
        };
        assert_eq!(args, ["pull", "small", "--set-default", "--name", "trial"]);
        entry.installed_alias = Some("--no-checksum".into());
        assert!(entry.action().is_none());
        entry.installed = false;
        assert_eq!(entry.button_label(), "Download");
        let Some(CatalogAction::Pull(args)) = entry.action() else {
            panic!("expected a new download");
        };
        assert_eq!(args, ["pull", "small", "--set-default"]);
    }

    #[test]
    fn protected_import_matching_the_catalog_selects_without_a_pull() {
        let mut entries = CatalogEntry::parse_json(
            r#"{"models":[{"name":"Small","id":"small","file":"light.gguf","repo":"owner/gguf",
            "installed":true,"installed_alias":"offline-copy","can_update":false}]}"#,
        )
        .unwrap();
        let mut item = entries.pop().unwrap();
        assert_eq!(item.button_label(), "Select installed");
        assert_eq!(
            item.action(),
            Some(CatalogAction::Select("offline-copy".into()))
        );
        item.installed_alias = Some("../missing".into());
        assert!(item.action().is_none());
    }

    #[test]
    fn reads_choice_and_boolean_without_claiming_availability() {
        let fixture = tempfile::tempdir().unwrap();
        let root = fixture.path();
        let marker = root.join("choice");
        fs::create_dir_all(root.join("full")).unwrap();
        assert_eq!(Install::load(&marker, root).profile, Profile::Unknown);
        for (raw, p) in [
            ("none", Profile::None),
            ("light", Profile::Light),
            ("full\n", Profile::Full),
        ] {
            fs::write(&marker, raw).unwrap();
            let s = Install::load(&marker, root);
            assert_eq!(s.profile, p);
            assert!(!s.files_found);
        }
        fs::write(root.join("full/config.json"), "{}").unwrap();
        let meta = root.join("full/nautical-model.json");
        fs::write(&meta, r#"{"fine_tuned":"false"}"#).unwrap();
        assert_eq!(Install::load(&marker, root).fine_tuned, None);
        fs::write(&meta, r#"{"fine_tuned":false}"#).unwrap();
        let s = Install::load(&marker, root);
        assert!(
            s.files_found
                && s.title().contains("upstream Qwen")
                && s.setup().contains("stock Qwen")
        );
    }
    #[test]
    fn inventory_only_offers_registered_payloads() {
        let raw = "MODELS\n  light\n    hf: /models/light -> absent\n    gguf: /models/light.gguf -> invalid (truncated)\n  full [active]\n    hf: /models/full -> present (hf, test, 1 GiB)\n    gguf: /models/full.gguf -> absent\nCUSTOM MODELS\n  my-file [default] (gguf, 250 MiB, checksums=1)\n    path: /user/my-file.gguf\n  old [missing] (gguf, 9 GiB, checksums=1)\nPROVIDERS\n  llama-server: available (/usr/bin/llama-server)\n  vllm-gpu: missing (/example)";
        let inventory = Inventory::parse(raw);
        assert!(inventory.recognized && inventory.broken && inventory.llama && !inventory.vllm_gpu);
        assert_eq!(inventory.choices.len(), 2);
        assert_eq!(inventory.choices[0].target, Target::Full);
        assert!(inventory.choices[1].gguf);
        assert_eq!(inventory.preferred(Some("full")), 0);
        assert_eq!(inventory.preferred(None), 1);
        assert!(Inventory::parse("unsupported").choices.is_empty());
    }
    #[test]
    fn a_missing_download_cannot_attach_its_update_to_another_alias() {
        let inventory = Inventory::parse(
            "MODELS\nCUSTOM MODELS\n  imported (gguf, 2 GiB, checksums=1)\n    path: /local/imported.gguf\n  absent [missing] (gguf, 1 GiB, checksums=1)\n    source: hf:test/old/missing.gguf@main\n  valid (gguf, 1 GiB, checksums=1)\n    path: /local/valid.gguf\n    source: hf:test/new/valid.gguf@r2\n",
        );
        assert_eq!(inventory.choices.len(), 2);
        assert!(inventory.choices[0].hf_source.is_none());
        assert_eq!(
            inventory.choices[1].hf_source.as_deref(),
            Some("hf:test/new/valid.gguf@r2")
        );
    }

    #[test]
    fn gguf_only_download_offers_both_auto_and_cpu_with_a_gpu_present() {
        let inventory = Inventory::parse(
            "MODELS\nCUSTOM MODELS\n  demo [default] (gguf, 3 GiB, checksums=1)\nPROVIDERS\n  llama-server: available\n  llama_gpu: available (vulkan/cuda)",
        );
        let item = &inventory.choices[0];
        assert!(inventory.prefer_gguf(item));
        assert!(inventory.launch_hint(item, 3).is_ok());
        assert!(inventory.launch_hint(item, 4).unwrap().contains("CPU-only"));
        assert!(inventory.launch_hint(item, 1).is_err());
    }

    #[test]
    fn light_in_a_vm_distinguishes_an_installed_gpu_runtime_from_a_gpu() {
        let raw = "MODELS\n  light\n    hf: /m/light -> present (hf, bnb4, 1 GiB)\n    gguf: /m/light.gguf -> present (1 GiB)\nPROVIDERS\n  nvidia_gpu: none (cuda only)\n  vllm-gpu: available (/bin/vllm)\n  vllm-cpu: missing (/cpu/vllm)\n  llama-server: available (/bin/llama-server)";
        let vm = Inventory::parse(raw);
        let light = &vm.choices[0];
        assert!(vm.prefer_gguf(light));
        assert!(vm.launch_hint(light, 3).is_ok());
        assert!(vm.launch_hint(light, 1).unwrap_err().contains("GGUF"));
        assert!(vm.launch_hint(light, 2).is_err());

        let hf = Inventory::parse(&raw.replace("present (1 GiB)", "absent"));
        assert!(
            hf.launch_hint(&hf.choices[0], 0)
                .unwrap_err()
                .contains("No NVIDIA GPU")
        );
        assert!(hf.launch_hint(&hf.choices[0], 3).is_err());

        let native =
            Inventory::parse(&raw.replace("none (cuda only)", "detected (cuda, total=16384 MiB)"));
        assert!(!native.prefer_gguf(light));
        assert!(native.launch_hint(light, 1).is_ok());
        let legacy = Inventory::parse(&raw.replace("nvidia_gpu:", "unknown:"));
        assert!(legacy.launch_hint(light, 0).is_ok());
        let cpu = Inventory::parse(&raw.replace("vllm-cpu: missing", "vllm-cpu: available"));
        assert!(cpu.launch_hint(light, 2).is_ok());
    }
    #[test]
    fn added_media_keeps_origin_visible_on_no_model_install() {
        let install = Install {
            profile: Profile::None,
            fine_tuned: Some(false),
            files_found: false,
        };
        let mut inventory = Inventory::default();
        assert_eq!(install.guide(&inventory).title, "No bundled model");
        inventory.choices.push(Choice {
            target: Target::Light,
            hf: false,
            gguf: true,
            default: false,
            hf_source: None,
        });
        let light = install.guide(&inventory);
        assert_eq!(light.title, "Available models");
        assert!(!light.detail.contains("Qwen") && !light.show_settings);
        inventory.choices.push(Choice {
            target: Target::Full,
            hf: true,
            gguf: false,
            default: false,
            hf_source: None,
        });
        let full = install.guide(&inventory);
        assert!(full.detail.contains("upstream Qwen") && full.show_settings);
    }
    #[test]
    fn cold_start_waits_for_submission_and_spaces_readiness_checks() {
        let mut watch = Launch::new(&Target::Light);
        assert_eq!(watch.progress(12), Progress::Preparing);
        watch.submitted();
        assert_eq!(watch.progress(12), Progress::Check);
        assert_eq!(watch.observe(&Server::Starting, "mode: light", 13), None);
        assert_eq!(watch.progress(17), Progress::Waiting);
        assert_eq!(watch.progress(18), Progress::Check);
        // An explicit refresh during warmup moves the next read forward too.
        assert_eq!(watch.observe(&Server::Starting, "mode: light", 121), None);
        assert_eq!(watch.progress(122), Progress::Waiting);
        assert_eq!(watch.progress(299), Progress::Check);
        assert_eq!(watch.progress(300), Progress::Expired);
        assert_eq!(Launch::new(&Target::Full).progress(301), Progress::Expired);
    }

    #[test]
    fn only_a_healthy_matching_server_is_a_success() {
        let mut watch = Launch::new(&Target::Custom("blue".into()));
        watch.submitted();
        for (status, expected) in [
            (
                "state: running\nmode: custom:blue\nhealth: ready",
                Outcome::Ready,
            ),
            (
                "state: running\nmode: custom:red\nhealth: ready",
                Outcome::DifferentModel,
            ),
            ("state: starting\nmode: light", Outcome::DifferentModel),
            (
                "state: running\nmode: custom:blue\nhealth: unreachable",
                Outcome::Unknown,
            ),
            ("state: running\nhealth: ready", Outcome::Unknown),
            ("state: failed", Outcome::Failed),
            ("state: stopped (no-ai)", Outcome::Stopped),
            ("", Outcome::Unknown),
        ] {
            assert_eq!(
                watch.observe(&Server::parse(status), status, 45),
                Some(expected)
            );
        }
    }

    #[test]
    fn readiness_requires_health() {
        assert_eq!(
            Server::parse("state: running\nhealth: unreachable"),
            Server::Unknown
        );
        assert_eq!(
            Server::parse("state: running\nhealth: ready"),
            Server::Running
        );
        assert_eq!(
            Server::parse("state: starting\nhealth: unreachable"),
            Server::Starting
        );
        assert_eq!(Server::parse("state: stopped (no-ai)"), Server::Stopped);
    }
}
