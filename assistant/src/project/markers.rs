//! Controlled, content-independent marker labels. Keep these stable for local
//! previews, saved project notes and the desktop array fields.
use super::Inventory;

impl Inventory {
    fn package(&mut self, language: &'static str, manager: &'static str) {
        self.toolchains.insert(language);
        self.manifests.insert(manager);
    }

    // Names are ASCII-lowercased before matching. Do not append them to any
    // result, diagnostic, stored note or prompt, even when detection fails.
    pub(super) fn file(&mut self, name: &str) {
        match name {
            "cargo.toml" => self.package("Rust", "Cargo"),
            "pyproject.toml" | "setup.py" | "setup.cfg" => {
                self.package("Python", "Python packaging")
            }
            "requirements.txt" | "requirements-dev.txt" | "requirements.in" => {
                self.package("Python", "pip requirements")
            }
            "pipfile" => self.package("Python", "Pipenv"),
            "package.json" => self.package("JavaScript", "Node package"),
            "deno.json" | "deno.jsonc" => self.package("Deno", "Deno package"),
            "go.mod" => self.package("Go", "Go modules"),
            "pom.xml" => self.package("JVM", "Maven"),
            "build.gradle" | "build.gradle.kts" => self.package("JVM", "Gradle"),
            "gemfile" => self.package("Ruby", "Bundler"),
            "composer.json" => self.package("PHP", "Composer"),
            "package.swift" => self.package("Swift", "Swift Package Manager"),
            "pubspec.yaml" => self.package("Dart", "Dart package"),
            "mix.exs" => self.package("Elixir", "Mix"),
            "pkgbuild" => self.package("Arch packaging", "Arch source package"),
            "flake.nix" => self.package("Nix", "Nix flake"),
            _ if name.ends_with(".csproj") || name.ends_with(".fsproj") => {
                self.package(".NET", ".NET project")
            }
            _ => {}
        }
        let lock = match name {
            "cargo.lock" => "Cargo",
            "poetry.lock" => "Poetry",
            "uv.lock" => "uv",
            "pdm.lock" => "PDM",
            "pipfile.lock" => "Pipenv",
            "package-lock.json" | "npm-shrinkwrap.json" => "npm",
            "yarn.lock" => "Yarn",
            "pnpm-lock.yaml" => "pnpm",
            "bun.lock" | "bun.lockb" => "Bun",
            "deno.lock" => "Deno",
            "go.sum" => "Go checksums",
            "gradle.lockfile" => "Gradle",
            "gemfile.lock" => "Bundler",
            "composer.lock" => "Composer",
            "package.resolved" => "Swift Package Manager",
            "pubspec.lock" => "Dart",
            "mix.lock" => "Mix",
            "flake.lock" => "Nix",
            "packages.lock.json" => "NuGet",
            _ => "",
        };
        if !lock.is_empty() {
            self.lockfiles.insert(lock);
        }
        let tool = match name {
            "makefile" | "gnumakefile" => "Make",
            "cmakelists.txt" => "CMake",
            "meson.build" => "Meson",
            "tsconfig.json" => "TypeScript",
            "rust-toolchain" | "rust-toolchain.toml" => "Rust",
            "justfile" => "Just",
            _ => match name.rsplit_once('.').map(|(_, ext)| ext) {
                Some("py") => "Python",
                Some("rs") => "Rust",
                Some("sh" | "bash" | "zsh") => "Shell",
                Some("ts" | "tsx") => "TypeScript",
                Some("js" | "jsx" | "mjs" | "cjs") => "JavaScript",
                Some("go") => "Go",
                Some("java" | "kt" | "scala") => "JVM",
                Some("c" | "cc" | "cpp" | "cxx") => "C or C++",
                Some("rb") => "Ruby",
                Some("cs" | "fs") => ".NET",
                Some("swift") => "Swift",
                _ => "",
            },
        };
        if !tool.is_empty() {
            self.toolchains.insert(tool);
        }
        let (labels, label) = match name {
            "dockerfile" | "containerfile" => (&mut self.deployment, "Container build"),
            "docker-compose.yml" | "docker-compose.yaml" | "compose.yml" | "compose.yaml" => {
                (&mut self.deployment, "Docker Compose")
            }
            "kustomization.yml" | "kustomization.yaml" => (&mut self.deployment, "Kustomize"),
            "chart.yaml" | "helmfile.yaml" => (&mut self.deployment, "Helm"),
            "ansible.cfg" => (&mut self.deployment, "Ansible"),
            "vagrantfile" => (&mut self.deployment, "Vagrant"),
            ".gitlab-ci.yml" | ".gitlab-ci.yaml" => (&mut self.ci, "GitLab CI"),
            "jenkinsfile" => (&mut self.ci, "Jenkins"),
            "azure-pipelines.yml" | "azure-pipelines.yaml" => (&mut self.ci, "Azure Pipelines"),
            "bitbucket-pipelines.yml" => (&mut self.ci, "Bitbucket Pipelines"),
            ".travis.yml" => (&mut self.ci, "Travis CI"),
            "pnpm-workspace.yaml" | "pnpm-workspace.yml" => {
                (&mut self.workspaces, "pnpm workspace")
            }
            "go.work" => (&mut self.workspaces, "Go workspace"),
            "settings.gradle" | "settings.gradle.kts" => (&mut self.workspaces, "Gradle settings"),
            "nx.json" => (&mut self.workspaces, "Nx"),
            "turbo.json" => (&mut self.workspaces, "Turborepo"),
            "lerna.json" => (&mut self.workspaces, "Lerna"),
            "pytest.ini" | "conftest.py" => (&mut self.tests, "pytest"),
            "tox.ini" => (&mut self.tests, "tox"),
            "readme" | "readme.md" | "readme.rst" | "readme.txt" => {
                (&mut self.documentation, "Overview")
            }
            "contributing.md" | "contributing.rst" => {
                (&mut self.documentation, "Contributor guide")
            }
            "changelog.md" | "changelog.rst" => (&mut self.documentation, "Change history"),
            "mkdocs.yml" | "mkdocs.yaml" => (&mut self.documentation, "MkDocs"),
            _ if name.starts_with("dockerfile.") || name.starts_with("containerfile.") => {
                (&mut self.deployment, "Container build")
            }
            _ if name.ends_with(".tf") => (&mut self.deployment, "Terraform"),
            _ if name.ends_with(".service") || name.ends_with(".timer") => {
                (&mut self.deployment, "systemd units")
            }
            _ if name.ends_with(".sln") || name.ends_with(".slnx") => {
                (&mut self.workspaces, ".NET solution")
            }
            _ if name.ends_with(".code-workspace") => (&mut self.workspaces, "VS Code workspace"),
            _ if name.ends_with("_test.go") => (&mut self.tests, "Go tests"),
            _ if name.ends_with("_test.py")
                || (name.starts_with("test_") && name.ends_with(".py")) =>
            {
                (&mut self.tests, "Python tests")
            }
            _ if name.starts_with("jest.config.") => (&mut self.tests, "Jest"),
            _ if name.starts_with("vitest.config.") => (&mut self.tests, "Vitest"),
            _ if name.starts_with("playwright.config.") => (&mut self.tests, "Playwright"),
            _ if name.starts_with("cypress.config.") => (&mut self.tests, "Cypress"),
            _ => return,
        };
        labels.insert(label);
    }

    pub(super) fn directory(&mut self, name: &str) {
        let (labels, label) = match name {
            "docs" | "doc" | "documentation" => {
                (&mut self.documentation, "Documentation directory")
            }
            "test" | "tests" | "spec" | "__tests__" => (&mut self.tests, "Test directory"),
            "e2e" => (&mut self.tests, "End-to-end test directory"),
            "k8s" | "kubernetes" => (&mut self.deployment, "Kubernetes directory"),
            "helm" | "charts" => (&mut self.deployment, "Helm directory"),
            "deploy" | "deployment" => (&mut self.deployment, "Deployment directory"),
            "infra" | "infrastructure" => (&mut self.deployment, "Infrastructure directory"),
            "apps" => (&mut self.workspaces, "Application group"),
            "services" => (&mut self.workspaces, "Service group"),
            "crates" => (&mut self.workspaces, "Rust crate group"),
            "packages" => (&mut self.workspaces, "Package group"),
            "libs" | "modules" => (&mut self.workspaces, "Library group"),
            _ => return,
        };
        labels.insert(label);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mixed_toolchain_summary_fits_one_note_and_never_copies_names() {
        let mut inventory = Inventory {
            truncated: true,
            ..Default::default()
        };
        for name in [
            "cargo.toml",
            "pyproject.toml",
            "requirements.txt",
            "pipfile",
            "package.json",
            "deno.json",
            "go.mod",
            "pom.xml",
            "build.gradle",
            "gemfile",
            "composer.json",
            "package.swift",
            "pubspec.yaml",
            "mix.exs",
            "pkgbuild",
            "flake.nix",
            "private-name.csproj",
            "cargo.lock",
            "poetry.lock",
            "uv.lock",
            "pdm.lock",
            "pipfile.lock",
            "package-lock.json",
            "yarn.lock",
            "pnpm-lock.yaml",
            "bun.lockb",
            "deno.lock",
            "go.sum",
            "gradle.lockfile",
            "gemfile.lock",
            "composer.lock",
            "package.resolved",
            "pubspec.lock",
            "mix.lock",
            "flake.lock",
            "packages.lock.json",
            "tsconfig.json",
            "makefile",
            "cmakelists.txt",
            "meson.build",
            "justfile",
            "dockerfile.production",
            "compose.yaml",
            "chart.yaml",
            "ansible.cfg",
            "private-name.tf",
            "private-name.timer",
            "private-name.sln",
            "pnpm-workspace.yaml",
            "go.work",
            "settings.gradle",
            "nx.json",
            "turbo.json",
            "lerna.json",
            ".gitlab-ci.yml",
            "readme.md",
            "pytest.ini",
            "jest.config.js",
            "private-name_test.go",
            "vitest.config.ts",
            "playwright.config.ts",
        ] {
            inventory.file(name);
        }
        for name in [
            "docs", "tests", "crates", "apps", "libs", "packages", "services", "k8s", "charts",
            "deploy", "infra",
        ] {
            inventory.directory(name);
        }
        let text = inventory.summary();
        assert!(text.contains("Partial inventory"));
        assert!(text.contains("more"));
        assert!(text.chars().count() <= 1500);
        assert!(!text.contains("private-name"));
        for (_, labels) in inventory.groups() {
            assert!(!labels.is_empty());
            assert!(
                labels
                    .iter()
                    .all(|label| label.is_ascii() && !label.contains('/'))
            );
        }
        assert!(inventory.deployment.contains("systemd units"));
        assert!(inventory.workspaces.contains("Rust crate group"));
        assert!(inventory.manifests.contains("Arch source package"));
        assert!(inventory.lockfiles.contains("Bun"));
    }
}
