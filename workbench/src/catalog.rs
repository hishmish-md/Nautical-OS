use crate::json;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProfileKind {
    Development,
    Hosting,
    Audit,
}

impl ProfileKind {
    pub fn parse(input: &str) -> Option<Self> {
        match input.to_ascii_lowercase().as_str() {
            "dev" | "development" => Some(Self::Development),
            "host" | "hosting" => Some(Self::Hosting),
            "audit" | "audits" | "defensive" | "defensive-audit" | "defensive-audits" => {
                Some(Self::Audit)
            }
            _ => None,
        }
    }

    pub fn id(&self) -> &'static str {
        match self {
            Self::Development => "development",
            Self::Hosting => "hosting",
            Self::Audit => "audit",
        }
    }
}

#[derive(Debug, Clone)]
pub struct CatalogEntry {
    pub name: &'static str,
    pub arch_packages: &'static [&'static str],
    pub distro_layer: &'static str,
    pub purpose: &'static str,
    pub safety_note: &'static str,
}

#[derive(Debug, Clone)]
pub struct CatalogProfile {
    pub id: &'static str,
    pub title: &'static str,
    pub summary: &'static str,
    pub guidance: &'static [&'static str],
    pub entries: &'static [CatalogEntry],
}

const DEV_ENTRIES: &[CatalogEntry] = &[
    CatalogEntry {
        name: "Rust Toolchain",
        arch_packages: &["rust"],
        distro_layer: "target",
        purpose: "Systems programming, offline CLI tools, Cargo workspaces",
        safety_note: "Use `cargo test --offline` when working without network access.",
    },
    CatalogEntry {
        name: "Python & uv",
        arch_packages: &["python", "python-pip", "python-pipx", "uv", "python-yaml"],
        distro_layer: "base + target",
        purpose: "Scripting, isolated virtualenvs, fast reproducible Python environments",
        safety_note: "Prefer `uv` virtualenvs over system-wide pip installs.",
    },
    CatalogEntry {
        name: "Go & Node.js",
        arch_packages: &["go", "nodejs", "npm"],
        distro_layer: "target",
        purpose: "Backend services, static web builds, local development servers",
        safety_note: "Disable framework telemetry and bind dev servers to 127.0.0.1.",
    },
    CatalogEntry {
        name: "C/C++ & Build Essentials",
        arch_packages: &["base-devel", "clang", "cmake", "ninja", "gdb"],
        distro_layer: "target",
        purpose: "Native compilation, debugging, and manual non-root makepkg builds",
        safety_note: "Run `makepkg` strictly as a non-root user after reviewing PKGBUILDs.",
    },
    CatalogEntry {
        name: "Git & Terminal Editors",
        arch_packages: &["git", "git-lfs", "github-cli", "neovim", "micro", "ripgrep", "fd", "fzf", "bat", "eza"],
        distro_layer: "target",
        purpose: "Version control, code search, and fast local editing",
        safety_note: "Inspect `git log -p` and verify commit/tag signatures on third-party repos.",
    },
];

const HOSTING_ENTRIES: &[CatalogEntry] = &[
    CatalogEntry {
        name: "Docker & Compose (Rootless User Session)",
        arch_packages: &["docker", "docker-compose", "docker-buildx", "rootlesskit", "slirp4netns", "fuse-overlayfs"],
        distro_layer: "target",
        purpose: "Opt-in user-session rootless containers via `nautical-workbench docker start|stop|verify`",
        safety_note: "WARNING: system `dockerd` runs as root (`docker` group is root-equivalent). Prefer Nautical's opt-in rootless user unit (`DOCKER_HOST=unix:///run/user/<uid>/docker.sock`) and bind ports to 127.0.0.1.",
    },
    CatalogEntry {
        name: "Podman (Optional Rootless Alternative)",
        arch_packages: &["podman", "podman-compose"],
        distro_layer: "optional (Arch extra)",
        purpose: "Daemonless, rootless OCI container execution compatible with compose.yaml",
        safety_note: "Recommended when you want container isolation without a root daemon.",
    },
    CatalogEntry {
        name: "Host Firewalls",
        arch_packages: &["nftables", "ufw"],
        distro_layer: "target",
        purpose: "Default-deny inbound packet filtering for local services",
        safety_note: "Keep dev services on loopback (127.0.0.1) so they are never exposed on LAN interfaces.",
    },
    CatalogEntry {
        name: "SSH & TLS Primitives",
        arch_packages: &["openssh", "openssl"],
        distro_layer: "base + target",
        purpose: "Key-based remote administration and local TLS certificate verification",
        safety_note: "Use Ed25519 keys, disable password auth on hosts, and verify certificates.",
    },
];

const AUDIT_ENTRIES: &[CatalogEntry] = &[
    CatalogEntry {
        name: "Firewall & Socket Inspection",
        arch_packages: &["nftables", "ufw", "lsof", "bind", "inetutils"],
        distro_layer: "target",
        purpose: "Verify listening sockets (`lsof -i -P -n`), firewall rules, and local DNS responses",
        safety_note: "Strictly defensive local inspection; no offensive scanning or exploitation tools.",
    },
    CatalogEntry {
        name: "Process & Binary Inspection",
        arch_packages: &["strace", "file", "diffutils", "openssl"],
        distro_layer: "base + target",
        purpose: "Trace syscalls on test binaries, inspect file types, diff configs, check TLS chains",
        safety_note: "Run untrusted samples only in isolated, non-privileged environments.",
    },
    CatalogEntry {
        name: "System Integrity & Snapshots",
        arch_packages: &["snapper", "snap-pac", "smartmontools", "archlinux-keyring"],
        distro_layer: "base + target",
        purpose: "Btrfs pre/post snapshots, disk health diagnostics, and Arch package key verification",
        safety_note: "Verify pacman/GPG signatures before trusting any third-party package.",
    },
    CatalogEntry {
        name: "Manual AUR Recipe Review",
        arch_packages: &["curl", "git", "base-devel", "diffutils"],
        distro_layer: "base + target",
        purpose: "Read-only PKGBUILD inspection via `nautical-workbench aur review <pkg>` after opt-in",
        safety_note: "AUR recipes are untrusted user scripts; never auto-execute or build as root.",
    },
];

pub const PROFILES: &[CatalogProfile] = &[
    CatalogProfile {
        id: "development",
        title: "Development Profile",
        summary: "Offline-capable compilers, runtimes, and editors shipped in Nautical Arch Linux (config/packages/base.txt & target.txt).",
        guidance: &[
            "Use `nautical-workbench create --template rust|python|web|compose|host-demo <dir>` for loopback-only starters.",
            "All starters disable telemetry and run without elevated privileges.",
        ],
        entries: DEV_ENTRIES,
    },
    CatalogProfile {
        id: "hosting",
        title: "Local Hosting & Containers Profile",
        summary: "Loopback-first container and service tooling with explicit least-privilege warnings.",
        guidance: &[
            "Always publish local dev containers on 127.0.0.1:<port>:<port>, never 0.0.0.0 by default.",
            "Try the 100% offline hosting demo with `nautical-workbench create --template host-demo <dir>`.",
            "Use `nautical-workbench docker preflight|start|verify|stop` for opt-in user-session rootless Docker (disabled by default; explicit DOCKER_HOST).",
            "Docker privilege warning: adding a user to the `docker` group grants root-equivalent access on the host.",
            "Prefer rootless user-session Docker or rootless Podman, and keep system docker.service disabled.",
        ],
        entries: HOSTING_ENTRIES,
    },
    CatalogProfile {
        id: "audit",
        title: "Defensive Audit Profile",
        summary: "Strictly defensive local inspection, firewall verification, snapshot hygiene, and source review tooling.",
        guidance: &[
            "Nautical Workbench ships no offensive tools, exploit frameworks, or automated network scanners.",
            "Verify open sockets, firewall rules, package signatures, and PKGBUILD diffs before trusting changes.",
        ],
        entries: AUDIT_ENTRIES,
    },
];

pub fn select_profiles(filter: Option<ProfileKind>) -> Vec<&'static CatalogProfile> {
    match filter {
        None => PROFILES.iter().collect(),
        Some(kind) => PROFILES.iter().filter(|p| p.id == kind.id()).collect(),
    }
}

pub fn render_text(profiles: &[&CatalogProfile]) -> String {
    let mut out = String::new();
    out.push_str("Nautical Workbench — Distro Capability Catalog\n");
    out.push_str("==============================================\n");
    out.push_str("Package alignment: Nautical config/packages/{base,target}.txt (no installs performed)\n");

    for profile in profiles {
        out.push('\n');
        out.push_str(&format!("[{}] {}\n", profile.id, profile.title));
        out.push_str(&format!("{}\n", profile.summary));
        for entry in profile.entries {
            out.push_str(&format!(
                "  - {} [{}] ({})\n",
                entry.name,
                entry.arch_packages.join(", "),
                entry.distro_layer
            ));
            out.push_str(&format!("      Purpose: {}\n", entry.purpose));
            out.push_str(&format!("      Note:    {}\n", entry.safety_note));
        }
        out.push_str("  Guidance:\n");
        for tip in profile.guidance {
            out.push_str(&format!("    * {tip}\n"));
        }
    }

    out
}

pub fn render_json(profiles: &[&CatalogProfile]) -> String {
    let mut out = String::from("{\n  \"profiles\": [\n");
    for (p_idx, profile) in profiles.iter().enumerate() {
        let p_comma = if p_idx + 1 < profiles.len() { "," } else { "" };
        out.push_str("    {\n");
        out.push_str(&format!("      \"id\": {},\n", json::escape_str(profile.id)));
        out.push_str(&format!("      \"title\": {},\n", json::escape_str(profile.title)));
        out.push_str(&format!("      \"summary\": {},\n", json::escape_str(profile.summary)));
        out.push_str(&format!("      \"guidance\": {},\n", json::str_array(profile.guidance)));
        out.push_str("      \"entries\": [\n");
        for (e_idx, entry) in profile.entries.iter().enumerate() {
            let e_comma = if e_idx + 1 < profile.entries.len() { "," } else { "" };
            out.push_str(&format!(
                "        {{\"name\": {}, \"arch_packages\": {}, \"distro_layer\": {}, \"purpose\": {}, \"safety_note\": {}}}{}\n",
                json::escape_str(entry.name),
                json::str_array(entry.arch_packages),
                json::escape_str(entry.distro_layer),
                json::escape_str(entry.purpose),
                json::escape_str(entry.safety_note),
                e_comma
            ));
        }
        out.push_str("      ]\n");
        out.push_str(&format!("    }}{p_comma}\n"));
    }
    out.push_str("  ]\n}\n");
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_profile_aliases() {
        assert_eq!(ProfileKind::parse("dev"), Some(ProfileKind::Development));
        assert_eq!(ProfileKind::parse("development"), Some(ProfileKind::Development));
        assert_eq!(ProfileKind::parse("hosting"), Some(ProfileKind::Hosting));
        assert_eq!(ProfileKind::parse("audit"), Some(ProfileKind::Audit));
        assert_eq!(ProfileKind::parse("defensive-audits"), Some(ProfileKind::Audit));
        assert_eq!(ProfileKind::parse("offensive"), None);
    }

    #[test]
    fn hosting_profile_includes_docker_warning_and_podman() {
        let profiles = select_profiles(Some(ProfileKind::Hosting));
        let rendered = render_text(&profiles);
        assert!(rendered.contains("root-equivalent"));
        assert!(rendered.contains("Podman"));
        assert!(rendered.contains("127.0.0.1"));
    }

    #[test]
    fn audit_profile_is_strictly_defensive() {
        let profiles = select_profiles(Some(ProfileKind::Audit));
        let rendered = render_text(&profiles);
        assert!(rendered.contains("no offensive tools"));
    }
}
