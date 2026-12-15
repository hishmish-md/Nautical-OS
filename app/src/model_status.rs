//! Keep the installer choice, validated model inventory and live server separate.
//! A marker alone cannot establish that inference works or that a model was trained.
use std::{
    env, fs,
    path::{Path, PathBuf},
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
                "A smaller model for lower VRAM. Start it in Models when you need it."
            }
            (Profile::Full, true, Some(false)) => {
                "This is stock Qwen without a Nautical fine-tune. Start it when you need it."
            }
            (Profile::Full, true, _) => {
                "The larger model needs more VRAM. Start it in Models when you need it."
            }
            (Profile::None, _, _) => {
                "Import a GGUF file for CPU chat or keep using the offline tools."
            }
            (Profile::Unknown, _, _) => "Check what is available or import a trusted local model.",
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
                "The installer skipped model setup. Import a local model or use Complete media to add one later."
            }
            Profile::Unknown => {
                "No installer profile is recorded. Use a local model or add one from Complete media."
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

#[derive(Clone, Debug)]
pub struct Choice {
    pub target: Target,
    pub gguf: bool,
    pub hf: bool,
    pub default: bool,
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
    pub vllm: bool,
    pub llama: bool,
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
        for raw in text.lines() {
            let line = raw.trim();
            if matches!(line, "MODELS" | "CUSTOM MODELS" | "PROVIDERS") {
                section = line;
                target = None;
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
                        });
                    }
                }
                "CUSTOM MODELS" => {
                    let Some((name, rest)) = line.split_once(' ') else {
                        continue;
                    };
                    if !valid_alias(name) || !raw.starts_with("  ") || raw.starts_with("    ") {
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
                    out.choices.push(Choice {
                        target: Target::Custom(name.into()),
                        hf: !gguf,
                        gguf,
                        default: tags.contains("default"),
                    });
                }
                "PROVIDERS" => {
                    if let Some((provider, state)) = line.split_once(':')
                        && state.trim().starts_with("available")
                    {
                        match provider {
                            "vllm-gpu" | "vllm-cpu" => out.vllm = true,
                            "llama-server" => out.llama = true,
                            _ => {}
                        }
                    }
                }
                _ => {}
            }
        }
        out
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
                "The server reported a failure. Review the technical details before retrying."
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

#[cfg(test)]
mod tests {
    use super::*;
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
        assert!(inventory.recognized && inventory.broken && inventory.llama && !inventory.vllm);
        assert_eq!(inventory.choices.len(), 2);
        assert_eq!(inventory.choices[0].target, Target::Full);
        assert!(inventory.choices[1].gguf);
        assert_eq!(inventory.preferred(Some("full")), 0);
        assert_eq!(inventory.preferred(None), 1);
        assert!(Inventory::parse("unsupported").choices.is_empty());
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
        });
        let light = install.guide(&inventory);
        assert_eq!(light.title, "Available models");
        assert!(!light.detail.contains("Qwen") && !light.show_settings);
        inventory.choices.push(Choice {
            target: Target::Full,
            hf: true,
            gguf: false,
            default: false,
        });
        let full = install.guide(&inventory);
        assert!(full.detail.contains("upstream Qwen") && full.show_settings);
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
