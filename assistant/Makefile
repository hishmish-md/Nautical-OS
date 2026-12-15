# Package staging is deliberately separate from installing a live policy.
CARGO ?= cargo
TARGET_DIR ?= $(if $(CARGO_TARGET_DIR),$(CARGO_TARGET_DIR),target)
BINARY ?= $(TARGET_DIR)/release/nautical
DESTDIR ?=
PREFIX ?= /usr
SYSCONFDIR ?= /etc
INSTALL ?= install
POLICY ?= packaging/assistant-policy.toml

.PHONY: build check install install-live install-files
build:
	$(CARGO) build --release --locked
check:
	$(CARGO) test --locked

# Reuse an explicitly staged artifact when packaging with no Rust toolchain.
install: $(BINARY)
	$(MAKE) install-files
install-live: $(BINARY)
	$(MAKE) install-files POLICY=packaging/live-policy.toml

$(BINARY):
	$(MAKE) build
	test -x "$(BINARY)"

install-files:
	test -f "$(BINARY)"
	$(INSTALL) -Dm755 "$(BINARY)" "$(DESTDIR)$(PREFIX)/bin/nautical"
	$(INSTALL) -Dm644 "$(POLICY)" "$(DESTDIR)$(SYSCONFDIR)/nautical/assistant-policy.toml"
	$(INSTALL) -Dm644 packaging/nautical-diagnostics.service "$(DESTDIR)$(PREFIX)/lib/systemd/user/nautical-diagnostics.service"
	$(INSTALL) -Dm644 packaging/nautical-diagnostics.timer "$(DESTDIR)$(PREFIX)/lib/systemd/user/nautical-diagnostics.timer"
	$(INSTALL) -Dm644 packaging/nautical.1 "$(DESTDIR)$(PREFIX)/share/man/man1/nautical.1"
	$(INSTALL) -Dm644 packaging/master.md "$(DESTDIR)$(PREFIX)/share/nautical/assistant/master.md"
	$(INSTALL) -Dm644 packaging/preferences.toml "$(DESTDIR)$(PREFIX)/share/nautical/assistant/preferences.toml"
	$(INSTALL) -Dm644 packaging/live-policy.toml "$(DESTDIR)$(PREFIX)/share/nautical/assistant/live-policy.toml"
	$(INSTALL) -d "$(DESTDIR)$(PREFIX)/share/bash-completion/completions" "$(DESTDIR)$(PREFIX)/share/zsh/site-functions" "$(DESTDIR)$(PREFIX)/share/fish/vendor_completions.d"
	"$(BINARY)" completions bash > "$(DESTDIR)$(PREFIX)/share/bash-completion/completions/nautical"
	"$(BINARY)" completions zsh > "$(DESTDIR)$(PREFIX)/share/zsh/site-functions/_nautical"
	"$(BINARY)" completions fish > "$(DESTDIR)$(PREFIX)/share/fish/vendor_completions.d/nautical.fish"
	chmod 644 "$(DESTDIR)$(PREFIX)/share/bash-completion/completions/nautical" "$(DESTDIR)$(PREFIX)/share/zsh/site-functions/_nautical" "$(DESTDIR)$(PREFIX)/share/fish/vendor_completions.d/nautical.fish"
