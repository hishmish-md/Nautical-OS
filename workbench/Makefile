PREFIX ?= /usr/local
BINDIR ?= $(PREFIX)/bin
MANDIR ?= $(PREFIX)/share/man
DATADIR ?= $(PREFIX)/share/doc/nautical-workbench
BASHCOMPDIR ?= $(PREFIX)/share/bash-completion/completions
ZSHCOMPDIR ?= $(PREFIX)/share/zsh/site-functions
FISHCOMPDIR ?= $(PREFIX)/share/fish/vendor_completions.d
SYSTEMD_USER_UNITDIR ?= $(PREFIX)/share/systemd/user

CARGO ?= cargo
CARGO_FLAGS ?= --release --offline
BIN_NAME := nautical-workbench
BIN_PATH := target/release/$(BIN_NAME)

.PHONY: all build test install uninstall clean

all: build

build:
	$(CARGO) build $(CARGO_FLAGS)

test:
	$(CARGO) test --offline

install: build
	install -Dm755 "$(BIN_PATH)" "$(DESTDIR)$(BINDIR)/$(BIN_NAME)"
	install -Dm644 "man/$(BIN_NAME).1" "$(DESTDIR)$(MANDIR)/man1/$(BIN_NAME).1"
	install -Dm644 "completions/$(BIN_NAME).bash" "$(DESTDIR)$(BASHCOMPDIR)/$(BIN_NAME)"
	install -Dm644 "completions/_$(BIN_NAME)" "$(DESTDIR)$(ZSHCOMPDIR)/_$(BIN_NAME)"
	install -Dm644 "completions/$(BIN_NAME).fish" "$(DESTDIR)$(FISHCOMPDIR)/$(BIN_NAME).fish"
	install -Dm644 "README.md" "$(DESTDIR)$(DATADIR)/README.md"
	install -Dm644 "docs/LAUNCHER_INTEGRATION.md" "$(DESTDIR)$(DATADIR)/LAUNCHER_INTEGRATION.md"
	install -Dm644 "docs/AUR_REVIEW_GUIDE.md" "$(DESTDIR)$(DATADIR)/AUR_REVIEW_GUIDE.md"
	install -Dm644 "docs/HOSTING_AND_CONTAINERS.md" "$(DESTDIR)$(DATADIR)/HOSTING_AND_CONTAINERS.md"
	install -Dm644 "systemd/user/docker.service" "$(DESTDIR)$(SYSTEMD_USER_UNITDIR)/docker.service"

uninstall:
	rm -f "$(DESTDIR)$(BINDIR)/$(BIN_NAME)"
	rm -f "$(DESTDIR)$(MANDIR)/man1/$(BIN_NAME).1"
	rm -f "$(DESTDIR)$(BASHCOMPDIR)/$(BIN_NAME)"
	rm -f "$(DESTDIR)$(ZSHCOMPDIR)/_$(BIN_NAME)"
	rm -f "$(DESTDIR)$(FISHCOMPDIR)/$(BIN_NAME).fish"
	rm -f "$(DESTDIR)$(SYSTEMD_USER_UNITDIR)/docker.service"
	rm -rf "$(DESTDIR)$(DATADIR)"

clean:
	$(CARGO) clean
